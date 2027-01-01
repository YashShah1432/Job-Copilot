"""Find the questions on a page. Reads only; changes nothing."""

import contextlib
import re
from dataclasses import dataclass
from typing import Literal

from playwright.sync_api import ElementHandle, Error, Frame, Page

from job_copilot.core.job_url import ATS_DOMAINS, employer_host, identify_site
from job_copilot.core.text import plain

type Kind = Literal[
    "text", "long_text", "select", "radio", "buttons", "checkbox", "combobox", "list", "file"
]

_FIELDS = "input, textarea, select"
# Workday asks many questions with a button that opens a list. Elsewhere such a button is often a
# menu, so it only counts there.
_LIST_BUTTONS = ("workday",)
# Ashby asks yes or no with two buttons that stay pressed.
_YES_NO_BUTTONS = "[role=group] > button[type=button][aria-pressed]"
# On these sites everything outside a pop-up is a search box.
_POPUP_ONLY = ("linkedin", "naukri")

# The entries that a field with several of them holds, by the buttons that take one out again.
ENTRIES = r"""
const buttonsOfEntries = el => {
  const isSearch = el.getAttribute('role') === 'combobox'
    || el.closest('[data-automation-id=multiSelectContainer]');
  if (!isSearch) return [];
  const other = 'input:not([type=hidden]), textarea, select';
  const inList = e => e.closest('[role=listbox], [role=option], ng-dropdown-panel');
  const wordsOf = b => (b.getAttribute('aria-label') || b.title || b.innerText || '').trim();
  const removes = /^(remove|clear|delete|deselect|unselect|dismiss)\b|\s(remove|clear|delete)$/i;
  const all = /^(clear|remove|delete|deselect)( all\b.*| selections?| value| search)?$/i;
  let found = [];
  let box = el.parentElement;
  for (let n = 0; box && box !== document.body && n < 8; box = box.parentElement, n++) {
    if ([...box.querySelectorAll(other)].some(e => e !== el && !inList(e))) break;
    const here = [...box.querySelectorAll('button, [role=button], [aria-label], [class*=remove i],'
      + '[data-automation-id=DELETE_charm]')].filter(b => b !== el && !inList(b)
        && b.checkVisibility()
        && (b.matches('[data-automation-id=DELETE_charm], [class*=remove i]')
          || (removes.test(wordsOf(b)) && !all.test(wordsOf(b)))));
    const inner = here.filter(b => !here.some(o => o !== b && b.contains(o)));
    if (inner.length) found = inner.map(button => {
      let text = wordsOf(button).replace(removes, '').trim();
      for (let e = button; (!text || text.length < 2) && e !== box; e = e.parentElement)
        text = e.innerText.trim();
      return {button, text};
    });
  }
  return found;
};
"""

# Sites often leave a field without a proper label, so the text around it is used instead.
_DESCRIBE = r"""(el, withLocked) => {
//ENTRIES
  const NOISE = new RegExp('^([*✱•:×]+|\\(?(required|optional)\\)?|attach|browse|enter manually'
    + '|(upload|choose|select)( a| your)? files?( \\(.*\\))?|drop files? here|or'
    + '|select\\.*|type (here|your response)\\.*'
    + '|(or )?drag and drop.*|accepted file types.*|dropbox|google drive|onedrive)$', 'i');
  const lines = text => (text || '').split('\n').map(line => line.trim())
    .filter(line => line && !NOISE.test(line));
  const root = el.getRootNode();
  // Some sites build each field as a component of its own, which nothing outside can look into.
  const above = e => e.parentElement || e.getRootNode().host;
  const closest = (e, wanted) => {
    for (; e; e = e.getRootNode().host) if (e.closest(wanted)) return e.closest(wanted);
    return null;
  };
  const inputs = 'input:not([type=hidden]), textarea, select';
  const fieldsIn = box => [...box.querySelectorAll('*')].flatMap(e =>
    [...(e.matches(inputs) ? [e] : []), ...(e.shadowRoot ? fieldsIn(e.shadowRoot) : [])]);
  const byId = ids => (ids || '').split(/\s+/)
    .map(id => id && root.getElementById(id)?.innerText || '').join('\n');
  const type = (el.getAttribute('type') || 'text').toLowerCase();
  const tag = el.tagName.toLowerCase();

  const ignored = ['hidden', 'submit', 'button', 'reset', 'image', 'search', 'password'];
  if (tag === 'input' && ignored.includes(type)) return null;
  // Company sites show a job search and a sign-up for new jobs beside their adverts.
  const form = closest(el, 'form');
  const name = form ? ['id', 'class', 'name', 'role', 'data-form-type']
    .map(key => form.getAttribute(key) || '').join(' ') : '';
  const isOther = new RegExp('job[-_ ]?alerts?|newsletter|mailing[-_ ]?list'
    + '|(^| )search( |$)|(^|[^a-z])search[-_ ]?(form|box|bar)|job[-_ ]?search', 'i').test(name);
  if (isOther && !form.querySelector('input[type=file], textarea')) return null;
  // Careers sites by Phenom show a chat window that asks "Are you interested in this job?".
  const chat = el.closest('[id*=chatbot i], [class*=chatbot i]');
  if (chat && !chat.contains(document.body) && !chat.querySelector('h1, [type=file]')) return null;
  // The select2 script hides the real list and shows its own beside it.
  const shownInstead = el.matches('.select2-hidden-accessible') && el.nextElementSibling;
  // LinkedIn's choices have no size at all. Their label draws the circle.
  const isChoice = ['radio', 'checkbox'].includes(type);
  const drawnBy = isChoice && !el.getBoundingClientRect().width && el.labels?.[0];
  const seen = shownInstead || drawnBy || el;
  const isLocked = Boolean(el.readOnly);
  if (el.disabled || (isLocked && !withLocked)) return null;
  if (closest(seen, '[aria-hidden=true], [inert]')) return null;
  // Uploads are normally hidden behind a button. Other hidden fields are traps for bots.
  if (type === 'file') {
    // A form can have a second upload for small screens, hidden together with its button.
    const offered = e => e.checkVisibility() || Boolean(e.parentElement?.checkVisibility());
    // On Deel the whole application is hidden until "Apply" is pressed.
    if (form && !form.checkVisibility()
        && ![...form.querySelectorAll('*')].some(e => e.checkVisibility())) return null;
    if (!offered(el) && [...root.querySelectorAll('input[type=file]')].some(offered)) return null;
  } else {
    const box = seen.getBoundingClientRect();
    // Styled choices, and lists that show the picked entry, keep the real field transparent.
    const choice = isChoice || el.getAttribute('role') === 'combobox';
    if (box.width < 2 || box.height < 2 || box.right + scrollX <= 0 || box.bottom + scrollY <= 0
        || !seen.checkVisibility({visibilityProperty: true, opacityProperty: !choice})) return null;
  }

  const pressable = tag === 'button' && el.hasAttribute('aria-pressed')
    ? [...el.parentElement.children].filter(e => e.matches('button[aria-pressed]')) : [];
  const isYesNo = pressable.map(e => e.innerText.trim().toLowerCase()).join() === 'yes,no';
  if (pressable.length && !isYesNo) return null;  // a toolbar, for example
  // On Lever, a list of places appears below while the user types.
  const findsPlaces = el.matches('.location-input')
    && el.parentElement.querySelector('.dropdown-results');
  const kind = isYesNo ? 'buttons' : tag === 'button' ? 'list' : tag === 'select' ? 'select'
    : tag === 'textarea' ? 'long_text'
    : el.getAttribute('role') === 'combobox' || findsPlaces ? 'combobox'
    : ['radio', 'checkbox', 'file'].includes(type) ? type : 'text';
  const group = kind === 'radio' && el.name
    ? [...root.querySelectorAll('input[type=radio]')]
        .filter(other => other.name === el.name && other.form === el.form)
    : isYesNo ? pressable : [el];
  const labelledBy = e => byId(e?.getAttribute('aria-labelledby'));
  const ownLabel = e => lines(e.labels?.[0]?.innerText)[0] || lines(labelledBy(e))[0]
    || lines(e.getAttribute('aria-label'))[0] || '';
  // Where each choice is labelled with the question, the text beside it is the answer.
  const beside = e => {
    let box = e;
    while (box.parentElement && !group.some(o => o !== e && box.parentElement.contains(o)))
      box = box.parentElement;
    return lines(box.innerText).join(' ');
  };
  const names = group.map(ownLabel);
  const isSame = kind === 'radio' && group.length > 1 && new Set(names).size === 1;
  const options = isSame ? group.map(e => beside(e) || e.value)
    : kind === 'radio' ? group.map((e, i) => names[i] || e.value)
    : isYesNo ? group.map(e => e.innerText.trim())
    : kind === 'select' ? [...el.options].filter(o => o.value).map(o => o.text.trim()) : [];

  let question = isYesNo ? lines(labelledBy(el.parentElement))[0] || ''
    : kind === 'radio' ? '' : ownLabel(el);
  let around = null;  // where the question was found, if the field has no label of its own
  const isComponent = root !== document;
  for (let box = above(isYesNo ? el.parentElement : el); !question && box; box = above(box)) {
    if (box === document.body) break;
    // Text beside another field belongs to that field.
    if ((isComponent ? fieldsIn(box) : [...box.querySelectorAll(inputs)])
        .some(e => !group.includes(e) && !e.closest('[aria-hidden=true]')
          && !(isYesNo && el.parentElement.contains(e)))) break;
    if (!isComponent && !group.every(e => box.contains(e))) continue;
    const choices = [...options, ...[...box.querySelectorAll('option')].map(o => o.text.trim())];
    question = lines(labelledBy(box))[0]
      || lines(box.innerText).find(line => !choices.includes(line))
      || (box.shadowRoot && lines(box.getAttribute('label'))[0]) || '';
    if (question) around = box;
  }
  question ||= el.placeholder || (isSame && names[0]) || '';
  if (!question && kind === 'select' && options.length && options.every(o => /^\+\d/.test(o)))
    question = 'Country code';

  // Some uploads are only labelled "From device". Their name in the page then tells the purpose.
  const codeName = `${el.name} ${el.id}`.replace(/([a-z])([A-Z])/g, '$1 $2');
  if (kind === 'file' && /(^|[^a-z])(resume|cv)([^a-z]|$)/i.test(codeName)
      && !/resume|cv|photo|picture|image|letter|certificate|mark ?sheet|transcript/i.test(question))
    question = `Resume: ${question}`;

  // The star can also be drawn by the style of the label.
  const drawn = e => e ? getComputedStyle(e, '::before').content
    + getComputedStyle(e, '::after').content : '';
  const choiceLabels = group.flatMap(e => [...(e.labels || [])]);
  const titles = around ? [...around.querySelectorAll('label, legend')]
    .filter(e => !choiceLabels.includes(e)) : kind === 'radio' ? [] : [el.labels?.[0]];
  const starred = /[*✱]/.test(question + (el.labels?.[0]?.innerText || '')
    + labelledBy(el) + labelledBy(el.closest('[role=group]')) + titles.map(drawn).join(''));
  const picked = el.closest('[class*=control]')
    ?.querySelector('[class*=single-value], [class*=singleValue]');
  // Workday shows what was chosen beside the field, which itself stays empty.
  const chosen = [...(el.closest('[data-automation-id=multiSelectContainer]')
    ?.querySelectorAll('[data-automation-id=selectedItem]') || [])];
  const shown = el.innerText?.trim() || '';
  const value = kind === 'list' ? (/^select one$/i.test(shown) ? '' : shown)
    : kind === 'select' ? (el.value && el.selectedOptions[0]?.text.trim() || '')
    : kind === 'radio' ? options[group.findIndex(e => e.checked)] || ''
    : isYesNo ? options[group.findIndex(e => e.getAttribute('aria-pressed') === 'true')] || ''
    : kind === 'checkbox' ? (el.checked ? 'yes' : '')
    : kind === 'file' ? el.files[0]?.name || ''
    : kind === 'combobox' ? picked?.innerText.trim()
      || buttonsOfEntries(el).map(e => e.text).join(', ') || el.value
    : el.value || chosen.map(e => e.innerText.trim()).join(', ');
  return {
    question, kind, options, value, number: type === 'number',
    first: group[0] === el,
    locked: isLocked,
    popup: Boolean(closest(el, '[role=dialog], [aria-modal=true], dialog')),
    required: starred || group.some(e => e.required || e.getAttribute('aria-required') === 'true'),
  };
}""".replace("//ENTRIES", ENTRIES)


@dataclass
class Field:
    question: str
    kind: Kind
    required: bool
    options: list[str]
    value: str
    number: bool
    in_popup: bool
    frame: Frame
    element: ElementHandle
    # Cannot be typed into, such as a date that is picked in a calendar.
    is_locked: bool = False
    # What to show the user if JobCopilot filled it in without being certain.
    to_check: str = ""


def read_form(page: Page, *, everywhere: bool = False, with_locked: bool = False) -> list[Field]:
    """Every question the user can see, in page order. A group of choices is one question.

    If a pop-up asks questions, only those count, not the page behind it, unless `everywhere`.
    Fields that nobody can type into are left out, unless `with_locked`.
    """
    fields = []
    for frame in page.frames:
        if not is_own_frame(frame, page):
            continue
        # The page can redraw while it is read. What disappears is picked up on the next read.
        with contextlib.suppress(Error):
            buttons = ", button[type=button][aria-haspopup=listbox]"
            has_list_buttons = site_of(frame.url) in _LIST_BUTTONS
            wanted = f"{_FIELDS}, {_YES_NO_BUTTONS}" + buttons * has_list_buttons
            for element in frame.locator(wanted).element_handles():
                about = element.evaluate(_DESCRIBE, with_locked)
                if about is None or not about["first"]:
                    continue
                fields.append(
                    Field(
                        question=_clean(about["question"]),
                        kind=about["kind"],
                        required=about["required"],
                        options=[_clean(option) for option in about["options"]],
                        value=about["value"],
                        number=about["number"],
                        in_popup=about["popup"],
                        frame=frame,
                        element=element,
                        is_locked=about["locked"],
                    )
                )
    if everywhere:
        return fields
    if site_of(page.url) in _POPUP_ONLY:
        return [f for f in fields if f.in_popup]
    # Checkboxes alone are most likely a cookie notice.
    if any(f.in_popup and f.kind != "checkbox" for f in fields):
        return [f for f in fields if f.in_popup]
    return fields


def site_of(url: str) -> str:
    """Like `identify_site`, but nothing for the browser's own pages, such as for an error."""
    try:
        return identify_site(url)
    except ValueError:
        return ""


def is_own_frame(frame: Frame, page: Page) -> bool:
    """Only the page itself and known application systems get the user's details, not adverts."""
    if frame == page.main_frame:
        return True
    try:
        same_site = employer_host(frame.url) == employer_host(page.url)
        return same_site or identify_site(frame.url) in ATS_DOMAINS
    except ValueError:
        return False


def _clean(text: str) -> str:
    # Page text is untrusted: drop control characters before it reaches the terminal.
    text = "".join(c for c in plain(text) if c.isprintable())
    return re.sub(r"\s*(?:[*✱]|\((?:required|optional)\))+\s*$", "", text, flags=re.I).strip()[:200]


def has_form(page: Page) -> bool:
    """Whether the page asks more than a search box or a newsletter does."""
    fields = [f for f in read_form(page) if f.kind != "checkbox"]
    return len(fields) > 2 or any(
        f.in_popup or f.kind == "file" or (f.kind in ("text", "long_text") and _is_words(f.value))
        for f in fields
    )


def _is_words(value: str) -> bool:
    """A number alone can be a setting, such as every how many days to send job alerts."""
    return any(letter.isalpha() for letter in value)
