"""The only place that clicks. It never clicks anything that could submit an application."""

import contextlib
import re
from collections.abc import Iterator

from playwright.sync_api import ElementHandle, Error, FilePayload, Page

from job_copilot.core.job_url import PORTAL_DOMAINS, employer_host, identify_site, main_domain
from job_copilot.core.text import contains_phrase, normalise

# The full wording must match. Anything else is left to the user.
_NEXT_STEP = frozenset(
    ("next", "next step", "continue", "save continue", "save and continue", "save next")
    + ("save and next", "review")
)
# These lead from a company's advert to its form. "Apply Manually" is how Workday goes on.
_OPENS_FORM = re.compile(
    r"apply(?: (?:now|online|here|manually|today|directly))?"
    r"|apply (?:now )?(?:for|to) (?:(?:this|the) )?"
    r"(?:job|position|role|vacancy|opening|opportunity)(?: (?:now|online|here))?"
    r"|(?:start|begin) (?:your |my |an |the )?application|i m interested"
    r"|(?:register|sign ?up|sign ?in|log ?in) (?:(?:and|to) )?apply(?: now)?"
)
# Some sites show a notice after "Apply now". Only these two kinds are passed, since elsewhere OK
# can mean "yes, send it" or "I agree".
_NOTICES = "dialog[open], [role=dialog], [role=alertdialog], [aria-modal=true]"
_PASSES_NOTICE = re.compile(r"ok|okay|got it|continue|proceed|i understand|understood")
_CLOSES_NOTICE = re.compile(r"|cancel|close|x|dismiss|not now")
_IS_NOTICE = re.compile(
    r"\b(?:log ?in|sign ?in|register|sign ?up)\b(?: \w+){0,4} (?:to|before) "
    r"(?:apply|applying|continue|proceed)\b"
    r"|\bbefore (?:you )?(?:apply|applying|start|begin)\b"
)
ASKS_CONSENT = re.compile(
    r"\b(?:agree\w*|accept\w*|consent\w*|terms|privacy|polic(?:y|ies)|confirm\w*|declare|certify"
    r"|are you sure|do you (?:want|wish)|would you like|by (?:clicking|pressing|continuing)"
    r"|(?:will|is going to|to) be (?:sent|submitted|shared)|(?:submit|send) (?:your|the|my|this))\b"
)
MAX_NOTICE = 500
_UPLOADS_RESUME = re.compile(
    r"(?:upload|attach|add)(?: (?:a|your|new|a new))? (?:resume|cv)(?: (?:or )?cv)?(?: file)?"
)
_COOKIES = r"(?: (?:the )?cookies)?"
_THEN = r"(?: and (?:close|continue|proceed|exit))?"
# What may be pressed in a notice about cookies, or in a window that lies in the way. The full
# wording must match, and `notices.py` makes sure that it is such a notice.
NOTICE_BUTTONS = {
    "refuses": re.compile(
        r"(?:i )?(?:reject|decline|refuse|deny|disagree|opt out|(?:do not|don t) (?:accept|allow"
        r"|agree|consent))(?: to| of)?(?: all| any)?(?: (?:(?:non|un) ?(?:essential|necessary"
        rf"|required)|optional|additional|other))?{_COOKIES}{_THEN}"
        r"|(?:i )?(?:use|accept|allow|agree to|keep|continue with)(?: only)?(?: the)?(?: strictly)?"
        rf" (?:essential|necessary|required){_COOKIES}(?: only)?{_THEN}"
        rf"|only (?:the )?(?:strictly )?(?:essential|necessary|required){_COOKIES}"
        rf"|(?:strictly )?(?:essential|necessary|required){_COOKIES} only"
        r"|continue without (?:accepting|agreeing|consent)"
    ),
    "settings": re.compile(
        r"(?:manage|modify|change|customi[sz]e|adjust|set|edit|choose|review|open)"
        r"(?: (?:my|your|all))?(?: (?:cookies?|privacy|consent))?"
        r"(?: (?:settings|preferences|choices|options|consent))?"
        r"|(?:cookies?|privacy|consent)(?: consent)? (?:settings|preferences|choices|options)"
        r"|(?:more |other )?(?:options|settings|preferences|choices)|let me choose"
    ),
    "saves": re.compile(
        r"(?:confirm|save|submit|apply|accept|allow)(?: (?:my|your|these|this|the))?"
        r"(?: (?:current|cookies?|privacy))? (?:choices?|selections?|selected|preferences|settings)"
        rf"{_COOKIES}{_THEN}|(?:save|confirm){_THEN}"
    ),
    "accepts": re.compile(
        rf"(?:yes )?(?:ok )?(?:i )?(?:accept|agree|allow|consent)(?: to)?(?: all| optional)?"
        rf"{_COOKIES}{_THEN}"
    ),
    "got_it": re.compile(
        r"ok(?:ay)?(?: (?:thanks|got it|continue))?|got it|i understand|understood|continue|dismiss"
        r"|i acknowledge|acknowledge"
    ),
    "closes": re.compile(
        r"close(?: (?:this |the )?(?:(?:cookies? |privacy )?(?:banner|notice|message)|window|dialog"
        r"|modal|pop ?up|overlay))?|dismiss(?: (?:this )?(?:banner|notice|message))?|hide"
    ),
    "no_thanks": re.compile(
        r"no(?: thanks| thank you)?|not (?:now|interested|today)"
        r"|(?:maybe |ask me |remind me )?later"
        r"|skip(?: for now)?|(?:don t|do not|never) (?:allow|share|show(?: this)?(?: again)?)|deny"
        r"|block|decline|stay (?:here|on this (?:site|page))|continue to (?:the )?(?:web)?site"
    ),
    # Leaves a card that only tells something, such as "Please review your details".
    "goes_on": re.compile(
        r"ok(?:ay)?(?: (?:thanks|got it|continue))?|got it|i understand|understood|continue"
        r"|proceed|next|start|begin|done|get started|let s (?:go|start|begin|get started)"
        r"|(?:continue|proceed|go) (?:to|with) (?:(?:my|your|the|this) )?"
        r"(?:application|profile|form)"
        r"|(?:start|begin) (?:(?:my|your|the) )?application"
        r"|review (?:(?:my|your|the) )?(?:application|profile|details|information)"
    ),
    # Goes on with what was begun, or keeps the user logged in.
    "keeps_on": re.compile(
        r"(?:continue|resume) where (?:i|you|we) left off"
        r"|(?:continue|resume|restore|open)(?: with)?(?: (?:my|your|the|this))?"
        r" (?:saved|previous|existing|last|unfinished|incomplete|draft)(?: (?:application|draft))?"
        r"|(?:resume|continue) (?:my |your |the )?(?:application|draft)"
        r"|(?:stay|keep me|remain) (?:signed|logged) in"
        r"|(?:extend|continue|keep)(?: (?:my|your|the))? session"
    ),
    # Says that the user's details are right, which the user lets JobCopilot do. Not "Confirm",
    # which can also send the application.
    "declares": re.compile(r"(?:i )?agree(?: and (?:continue|proceed))?|continue|proceed|next"),
}
# These may stand in a form, where a button sends it unless the site says otherwise.
_MAY_STAND_IN_FORM = ("goes_on", "keeps_on", "declares")
_MAY_SEND = re.compile(r"\b(?:submit|send|finish|complete|apply)\b")
_FINAL = re.compile(r"\b(?:submit|apply|send|finish|complete|confirm|pay|post)\b")

_DESCRIBE_BUTTON = """el => ({
  texts: [el.innerText || el.value || ''],
  hints: [el.getAttribute('aria-label') || '', el.title || '', el.id || '', el.name || ''],
  submits: Boolean(el.form) && el.type === 'submit',
})"""
_IS_PLAIN_OPTION = """el => el.matches('[role=option], .dropdown-results > .dropdown-location')
  && !el.closest('a, input, [role=button], [role=link]')
  && (!el.closest('button') || el.matches('[role=listbox] > button[type=button]'))"""
# What takes one entry out of a field with several, such as the cross on "Python".
_REMOVES = re.compile(
    r"(?:remove|clear|delete|deselect|unselect|dismiss)(?: \S.*)?"
    r"|\S.* (?:remove|clear|delete)|x|\u00d7"
)
_NO_ENTRY = re.compile(r"\b(?:submit|send|apply|application|account|profile|all)\b")
_REMOVER = """el => {
  const button = el.closest('button, [role=button]') || el;
  return {
    text: button.getAttribute('aria-label') || button.title || button.innerText || '',
    isButton: button.matches('button, [role=button], [data-automation-id=DELETE_charm],'
      + '[class*=remove i]:not(input)'),
    leads: Boolean(button.closest('a[href], [type=submit]'))
      || (button.tagName === 'BUTTON' && button.type === 'submit' && Boolean(button.form)
          && !button.matches('[class*=badge] *, [class*=value] *, [class*=chip] *,'
            + '[class*=tag] *')),
  };
}"""
_WORKS_HERE = re.compile(
    r"(?:i |you |yes i )*(?:currently|still|presently) (?:work|working|employed)"
    r"(?: (?:here|there|for|at|in)\b.*)?"
    r"|(?:this is )?(?:my |your )?(?:current|present)"
    r"(?: (?:job|employer|employment|role|position|company))?"
    r"|(?:till|until|to) (?:date|now|present)|present"
)
_ADDS_JOB = re.compile(
    r"(?:(?:add|plus)(?: circle)?(?: outline)? )?"  # an icon that is a word
    r"add(?: (?:a|an|another|more|new|additional|your))*(?: (?:work|job|past|previous|employment"
    r"|professional))?(?: (?:experiences?|organi[sz]ation|employment|employer|job|position|history"
    r"|work|company))?"
)
_ABOUT_JOBS = re.compile(
    r"\b(?:experience|employment|work|job|career) ?(?:history|details|experience)?\b"
)
# The heading of a part that is about nothing else, where no job was entered yet.
_JOBS_ONLY = re.compile(
    r"(?:\d+ )?(?:(?:my|your|previous|past|relevant) )?"
    r"(?:(?:work|professional|employment|job|career)(?: and employment)? (?:experiences?|history)"
    r"|experiences?|employment|work)(?: (?:details|history|information))?"
)
_HEADING_ABOVE = """el => {
  for (let box = el; box && box !== document.body; box = box.parentElement) {
    const heading = box.querySelector('h1, h2, h3, h4, h5, legend, [role=heading]');
    if (heading) return heading.innerText;
  }
  return '';
}"""
_IS_CALENDAR = """el => el.matches('input[readonly]')
  || Boolean(el.matches('button[type=button], button:not([type=submit])')
    && /calendar|date/i.test(`${el.getAttribute('aria-label') || ''} ${el.className}`))"""
_IS_CALENDAR_CELL = """el => Boolean(el.closest('mat-calendar, .mat-calendar'))
  && el.matches('.mat-calendar-body-cell, .mat-calendar-period-button,'
    + '.mat-calendar-previous-button, .mat-calendar-next-button')"""
_IS_CHOICE = """el => el.matches('[role=group] > button[type=button][aria-pressed]')
  && /^(yes|no)$/i.test(el.innerText.trim())"""
_IS_SEARCH_BOX = """el => el.matches('input[role=combobox], input.location-input')
  && ['text', 'search'].includes(el.type) && !el.closest('button, a, [role=button], [role=link]')"""
# Workday's fields that take several entries. They search only once Enter is pressed.
_IS_WORKDAY_SEARCH = "el => el.matches('[data-automation-id=multiSelectContainer] input')"
_IS_LIST_BUTTON = "el => el.matches('button[type=button][aria-haspopup=listbox]')"
_DESCRIBE_WAY_IN = """el => ({
  text: el.innerText || el.value || '',
  inForm: Boolean(el.closest('form')),
  inMenu: el.matches('[role=menuitem]'),
  inChat: [el.closest('[id*=chatbot i], [class*=chatbot i]')].some(chat =>
    chat && !chat.contains(document.body) && !chat.querySelector('h1, [type=file]')),
  link: el.closest('a[href]')?.href || '',
})"""
_WAYS_IN = "button, input[type=button], [role=button], [role=menuitem], a"
_IN_MENU = " (in the menu)"
# What stands around each of several buttons, up to where the next one begins.
_AROUND_EACH = """buttons => buttons.map(button => {
  let box = button;
  while (box.parentElement && !buttons.some(b => b !== button && box.parentElement.contains(b)))
    box = box.parentElement;
  return box.innerText || '';
})"""
_IS_BESIDE = """(el, heading) => Math.abs(
  el.getBoundingClientRect().top - heading.getBoundingClientRect().bottom) < 300"""
_SWITCH_OFF = """box => box.querySelectorAll(
  'input[type=checkbox]:checked:not(:disabled), [role=switch][aria-checked=true]:not(:disabled)'
).forEach(option => { if (option.getAttribute('aria-disabled') !== 'true') option.click(); })"""
_PUBLISHED_JOBS = """() => [...document.querySelectorAll('script[type="application/ld+json"]')]
  .flatMap(script => script.textContent.match(/"JobPosting"/g) || []).length
  || document.querySelectorAll('[itemtype$="schema.org/JobPosting"]').length"""
_ACCOUNT = r"(?:an |a |your |my |the |new )*"
_CODE_WORD = r"(?:code|otp|pin|passcode)"
_NAMES_CODE = re.compile(rf"\b{_CODE_WORD}\b")
# What sends a login, a sign-up, an email address or an emailed code. The full wording must match.
_ACCOUNT_BUTTONS = {
    "log_in": r"(?:sign ?in|log ?in)(?: now| securely)?|continue|next|submit",
    "sign_up": rf"create(?: {_ACCOUNT}(?:account|profile))?|(?:sign ?up|register)(?: now)?"
    r"|continue|next(?: step)?"
    r"|agree (?:and )?(?:continue|join|create account)",
    "email": r"next|continue(?: with email)?|sign ?in|log ?in"
    rf"|(?:send|get|request|email)(?: me)? {_ACCOUNT}(?:(?:verification|security|one time|login) )?"
    + _CODE_WORD,
    "code": r"(?:verify|confirm|validate|activate|submit)"
    rf"(?: {_ACCOUNT}(?:{_CODE_WORD}|account|e ?mail(?: address)?|identity))?"
    r"(?: and (?:continue|proceed|sign ?in|log ?in))?"
    r"|continue|next|proceed|done|sign ?in|log ?in|create account",
}
# On a page of a login that asks nothing itself, such as one that shows where the code will go.
_LONE_BUTTONS = {
    "send_code": rf"(?:send|get|request|email)(?: me)? {_ACCOUNT}"
    rf"(?:(?:verification|security|one time|login) )?{_CODE_WORD}",
    "go_on": r"continue|next",
}
_ASKS = """() => [...document.querySelectorAll('input, textarea, select')].some(el =>
  !['hidden', 'submit', 'button'].includes(el.type) && !el.disabled && !el.readOnly
  && el.checkVisibility({visibilityProperty: true, opacityProperty: true}))"""
# What leads from one of these pages to another one.
_ACCOUNT_LINKS = {
    "log_in": r"(?:already (?:have an account|registered|a member) )?(?:sign ?in|log ?in)"
    r"(?: here| now| to your account)?",
    "sign_up": r"(?:new user |not registered(?: yet)? |don t have an account(?: yet)? )?"
    rf"(?:create {_ACCOUNT}(?:account|profile)|sign ?up|register)(?: now| here| for free)?"
    r"|(?:i m a )?new (?:user|candidate|applicant)s?(?: registration)?"
    r"|start (?:an |a new |your |new )?application",  # beside Accenture's login
    "with_password": r"(?:sign ?in|log ?in|sign ?up|register|continue)"
    r" with (?:e ?mail(?: address)?|(?:a )?password)"
    r"|use (?:a )?password(?: instead)?"
    r"|(?:use|try|with) (?:your |an )?e ?mail(?: address| id)?(?: instead)?",
    "new_code": rf"(?:re ?send|send|get|request)(?: me)? {_ACCOUNT}"
    rf"(?:(?:verification|security|one time|login) )?{_CODE_WORD}(?: again)?"
    r"|re ?send(?: e ?mail)?|send (?:it )?again",
}
# SuccessFactors shows its privacy statement in a window, in place of a box to tick.
_READ_AND_ACCEPT = re.compile(
    r"(?:please )?read and (?:accept|agree to) (?:the |our )?(?:\w+ ){0,3}"
    r"(?:privacy|terms|polic(?:y|ies)|conditions)\b[\w ]{0,40}"
)
_ACCEPT = re.compile(r"(?:i )?(?:accept|agree)(?: and continue)?")
_IS_ABOUT_TERMS = """el => /privacy|terms|consent/i.test(el.innerText)
  && !el.querySelector('input:not([type=hidden]), textarea, select')"""
_LINKS = "a, button, input[type=button], [role=button], [role=link], [role=tab]"
_SENDS_APPLICATION = re.compile(r"\b(?:submit|send|complete|finish)\b.*\bapplication\b|^apply\b")
# Looks at what is around the fields of a login. Nothing there may belong to an application.
_ONLY_ACCOUNT = r"""(box, [anchors, mayAskMore]) => {
  const shown = el => {
    const rect = el.getBoundingClientRect();
    return rect.width > 1 && rect.height > 1
      && rect.right + scrollX > 0 && rect.bottom + scrollY > 0
      && !el.closest('[aria-hidden=true], [inert]')
      && el.checkVisibility({visibilityProperty: true, opacityProperty: true});
  };
  if (box.querySelector('input[type=file]')) return false;
  const others = [...box.querySelectorAll('input, textarea, select')]
    // An email address that is only shown is the one that the password or the code is for.
    .filter(el => !((el.disabled || el.readOnly) && el.value.includes('@')))
    .filter(el => !anchors.includes(el) && shown(el)
      && !['hidden', 'checkbox', 'radio', 'submit', 'button', 'search'].includes(el.type));
  return mayAskMore ? !others.some(el => el.matches('textarea')) : !others.length;
}"""
_STEPS_BETWEEN = """(el, field) => {
  let steps = 0;
  for (let box = field; box && !box.contains(el); box = box.parentElement) steps++;
  return steps;
}"""
_BUTTONS = "button, input[type=button], input[type=submit], [role=button]:not(a)"
# Links that lead nowhere, and only run a script of the page.
_PLAIN_LINKS = "a:not([href]), a[href='#'], a[href^='javascript:' i]"
# Workday lays an empty button over the real one, and calls it "Submit" or like the real one.
_TEXT_BELOW = """el => {
  if ((el.innerText || el.value || '').trim()) return '';
  const middle = (box => [box.x + box.width / 2, box.y + box.height / 2])(
    el.getBoundingClientRect());
  const below = [...(el.parentElement?.children || [])].find(other => {
    const box = other.getBoundingClientRect();
    return other !== el && other.matches('button, input[type=submit]') && box.width
      && Math.abs(box.x + box.width / 2 - middle[0]) < 5
      && Math.abs(box.y + box.height / 2 - middle[1]) < 5;
  });
  return below ? below.innerText || below.value || '' : '';
}"""
MAX_LEVELS = 15
WINDOW_WAIT_MS = 8000
# A cookie notice may cover the button.
CLICK_WAIT_MS = 3000
KEY_PAUSE_MS = 150
# One block can lie within another one. The last to end lets the user send the form again.
_BLOCK = """() => {
  window.__jobCopilotBlock ??= e => { e.preventDefault(); e.stopImmediatePropagation(); };
  window.__jobCopilotBlocks = (window.__jobCopilotBlocks || 0) + 1;
  window.addEventListener('submit', window.__jobCopilotBlock, true);
}"""
_UNBLOCK = """() => {
  window.__jobCopilotBlocks = Math.max(0, (window.__jobCopilotBlocks || 0) - 1);
  if (!window.__jobCopilotBlocks)
    window.removeEventListener('submit', window.__jobCopilotBlock, true);
}"""


class UnsafeClickError(Exception):
    """The automation tried to click something that is not on the allowlist."""


def click_next(page: Page, *, in_dialog: bool = False) -> bool:
    """Go to the form's next step. Returns False if there is not exactly one safe button."""
    buttons = _buttons(page, in_dialog=in_dialog)
    safe = [b for b in buttons if b.is_visible() and b.is_enabled() and _is_next_step(b)]
    if len(safe) != 1:
        return False
    safe[0].click()
    return True


def press_notice_button(
    button: ElementHandle, kind: str, wording: str, page: Page | None = None
) -> None:
    """Press a button of a notice that lies over a page. Nothing can be sent with it.

    `wording` is what it says, or the label of one that only shows a cross. With `page`, forms are
    kept from being sent meanwhile.
    """
    may_stand_in_form = page is not None and kind in _MAY_STAND_IN_FORM
    submits = button.evaluate(_DESCRIBE_BUTTON)["submits"] and not may_stand_in_form
    if submits or not NOTICE_BUTTONS[kind].fullmatch(wording):
        raise UnsafeClickError("Not a button of a notice")
    with submissions_blocked(page) if page else contextlib.nullcontext():
        try:
            button.click(timeout=CLICK_WAIT_MS, no_wait_after=True)
        except Error:  # another notice lies over it
            button.evaluate("el => el.click()")


def switch_off_cookies(settings: ElementHandle) -> None:
    """Untick what is optional in the cookie settings of a site."""
    settings.evaluate(_SWITCH_OFF)


def shows_final_button(page: Page) -> bool:
    """Whether the application could be sent from the page that is open."""
    return any(
        b.is_visible() and _MAY_SEND.search(_wording(b))
        for b in page.locator(_BUTTONS).element_handles()
    )


def upload_with_button(page: Page, file: FilePayload, *, in_dialog: bool = False) -> bool:
    """Give the resume to an "Upload resume" button that has no field of its own to fill."""
    for button in _buttons(page, in_dialog=in_dialog):
        about = button.evaluate(_DESCRIBE_BUTTON)
        is_upload = _UPLOADS_RESUME.fullmatch(normalise(about["texts"][0]))
        if about["submits"] or not is_upload or not button.is_visible() or not button.is_enabled():
            continue
        with contextlib.suppress(Error):  # it did not ask for a file
            with page.expect_file_chooser(timeout=CLICK_WAIT_MS) as chooser:
                button.click(timeout=CLICK_WAIT_MS)
            chooser.value.set_files(file)
            return True
    return False


def shows_next(page: Page, *, in_dialog: bool = False) -> bool:
    """Whether a button leads to another step, also one that is left to the user."""
    buttons = _buttons(page, in_dialog=in_dialog)
    texts = [b.evaluate(_DESCRIBE_BUTTON)["texts"][0] for b in buttons if b.is_visible()]
    return any(normalise(text) in _NEXT_STEP for text in texts)


def _buttons(page: Page, *, in_dialog: bool) -> list[ElementHandle]:
    scope = page.locator("[role=dialog], [aria-modal=true], dialog") if in_dialog else page
    return scope.locator(_BUTTONS).element_handles()


def open_form(page: Page, pressed: frozenset[str] = frozenset(), title: str = "") -> str | None:
    """Go from a company's advert to its form, such as with "Apply now". Returns the button's text.

    "Apply now" can also open a menu with "Apply now" in it, so that one counts as another button.
    Only for a page where nothing is filled in yet. Never on a portal, where Apply can send the
    application at once. Buttons in `pressed` are left alone, since they did not help. On a page
    with several jobs, `title` tells which one is meant.
    """
    if identify_site(page.url) in PORTAL_DOMAINS:
        return None
    found: list[tuple[str, str, ElementHandle]] = []
    for button in page.locator(_WAYS_IN).element_handles():
        with contextlib.suppress(Error):  # the page can redraw meanwhile
            about = button.evaluate(_DESCRIBE_WAY_IN)
            text, link = normalise(about["text"]), about["link"]
            if not _OPENS_FORM.fullmatch(text) or about["inForm"] or about["inChat"]:
                continue
            text += _IN_MENU if about["inMenu"] else ""
            if text in pressed:
                continue
            if button.is_visible() and button.is_enabled() and _is_way_in(link):
                found.append((text, link, button))
    found = [way for way in found if way[0].endswith(_IN_MENU)] or found  # an open menu comes first
    # Several of them may belong to different jobs, unless the page is about a single one.
    is_same = len(found) == 1 or (len({link for _, link, _ in found}) == 1 and found[0][1])
    if found and not is_same and page.evaluate(_PUBLISHED_JOBS) != 1:
        around = page.evaluate(_AROUND_EACH, [button for _, _, button in found])
        named = _named(found, around, normalise(title))
        found = named if len(named) == 1 else _beside_heading(page, normalise(title), found)
        if not found:
            return None
    if not found:
        return None
    text, _, button = found[0]
    with submissions_blocked(page):
        try:
            button.click(timeout=CLICK_WAIT_MS)
        except Error:
            with contextlib.suppress(Error):  # the click worked, and the page is gone
                button.evaluate("el => el.click()")
    return text


def pass_notice(page: Page) -> bool:
    """Press OK in a notice that a company's "Apply now" opened, such as "Please log in to apply".

    Never one that asks something, needs an agreement or could send anything. The rest is left to
    the user.
    """
    if identify_site(page.url) in PORTAL_DOMAINS:
        return False
    for window in page.locator(_NOTICES).element_handles():
        with contextlib.suppress(Error):  # the page can redraw meanwhile
            shown = window.inner_text()
            text = normalise(shown)
            if not window.is_visible() or "?" in shown or len(text) > MAX_NOTICE:
                continue
            if not _IS_NOTICE.search(text) or ASKS_CONSENT.search(text):
                continue
            if window.query_selector("form, input:not([type=button]), textarea, select"):
                continue
            buttons = [(b, _wording(b)) for b in window.query_selector_all(_WAYS_IN)]
            shown_ones = [(b, wording) for b, wording in buttons if b.is_visible()]
            goes_on = [b for b, wording in shown_ones if _PASSES_NOTICE.fullmatch(wording)]
            others = [w for _, w in shown_ones if not _PASSES_NOTICE.fullmatch(w)]
            if len(goes_on) != 1 or not all(_CLOSES_NOTICE.fullmatch(w) for w in others):
                continue
            with submissions_blocked(page):
                goes_on[0].click(timeout=CLICK_WAIT_MS, no_wait_after=True)
            return True
    return False


def _beside_heading(
    page: Page, title: str, ways: list[tuple[str, str, ElementHandle]]
) -> list[tuple[str, str, ElementHandle]]:
    """The button beside the page's own heading, if that is this job.

    Pages about one job repeat the button, such as at the end.
    """
    heading = next((h for h in page.locator("h1").element_handles() if h.is_visible()), None)
    if heading is None or not title or normalise(heading.inner_text()) != title:
        return []
    return [way for way in ways if way[2].evaluate(_IS_BESIDE, heading)][:1]


def _named[T](ways: list[T], around: list[str], title: str) -> list[T]:
    """Those next to the job's title, or to a longer one if none has exactly this."""
    exact = [title in map(normalise, text.splitlines()) for text in around]
    longer = [contains_phrase(normalise(text), title) for text in around]
    fits = exact if any(exact) else longer
    return [way for way, is_named in zip(ways, fits, strict=True) if title and is_named]


def _is_way_in(link: str) -> bool:
    """Whether a link can lead to a form of the company: not an email, nor a portal's login."""
    if not link:
        return True
    try:
        return identify_site(link) not in PORTAL_DOMAINS
    except ValueError:
        return link.casefold().startswith("javascript:")


def send_account_form(kind: str, fields: list[ElementHandle]) -> bool:
    """Press the button of a login, sign-up, email or code page. Returns whether there was one.

    Workday lays a second button over its own one, so there can be several with the same text.
    """
    for button, _ in _account_buttons(kind, fields):
        with contextlib.suppress(Error):
            button.click(timeout=CLICK_WAIT_MS, no_wait_after=True)
            return True
    return False


def account_button(kind: str, fields: list[ElementHandle]) -> str:
    """The text of the button that `send_account_form` would press, or nothing."""
    return next((text for _, text in _account_buttons(kind, fields)), "")


def _account_buttons(kind: str, fields: list[ElementHandle]) -> list[tuple[ElementHandle, str]]:
    """These buttons send a form, so everything around `fields` is checked first.

    Nothing in it may belong to an application, and no button near them may send one.
    """
    wording = re.compile(_ACCOUNT_BUTTONS[kind])
    box: ElementHandle | None = fields[0]
    for _ in range(MAX_LEVELS):
        box = box.evaluate_handle("el => el.parentElement").as_element() if box else None
        if box is None or not box.evaluate(_ONLY_ACCOUNT, [fields, kind == "sign_up"]):
            return []
        if not box.evaluate("(box, fields) => fields.every(f => box.contains(f))", fields):
            continue
        texts = [(b, _wording(b)) for b in box.query_selector_all(_BUTTONS) if b.is_visible()]
        if any(_SENDS_APPLICATION.search(text) for _, text in texts):
            return []
        texts = [(b, normalise(b.evaluate(_TEXT_BELOW)) or text) for b, text in texts]
        found = [(b, text) for b, text in texts if wording.fullmatch(text) and b.is_enabled()]
        if kind == "code":  # beside "Next", the one that checks the code comes first
            found = [(b, text) for b, text in found if _NAMES_CODE.search(text)] or found
        if found:
            return found if len({text for _, text in found}) == 1 else []
    return []


def lone_button(page: Page, kind: str) -> ElementHandle | None:
    """The one button of this kind on a page that has nothing to fill in, nor anything to send."""
    if page.evaluate(_ASKS):
        return None
    texts = [(b, _wording(b)) for b in page.locator(_BUTTONS).element_handles() if b.is_visible()]
    if any(_SENDS_APPLICATION.search(text) for _, text in texts):
        return None
    wording = re.compile(_LONE_BUTTONS[kind])
    found = [b for b, text in texts if wording.fullmatch(text) and b.is_enabled()]
    return found[0] if len(found) == 1 else None


def press_lone_button(page: Page, kind: str) -> bool:
    """Only for a login that is under way. Returns whether there was such a button."""
    with contextlib.suppress(Error):  # the page can redraw meanwhile
        if button := lone_button(page, kind):
            button.click(timeout=CLICK_WAIT_MS, no_wait_after=True)
            return True
    return False


def follow_account_link(page: Page, to: str, field: ElementHandle | None = None) -> bool:
    """Change between logging in and signing up, choose a password, or ask for a new code.

    Takes the one closest to `field`. Never follows a link to another site.
    """
    found: list[tuple[int, ElementHandle]] = []
    for link in _account_links(page, to):
        with contextlib.suppress(Error):  # the page can redraw meanwhile
            found.append((link.evaluate(_STEPS_BETWEEN, field) if field else 0, link))
    for _, link in sorted(found, key=lambda entry: entry[0]):
        with contextlib.suppress(Error):
            link.click(timeout=CLICK_WAIT_MS, no_wait_after=True)
            return True
    return False


def shows_account_link(page: Page, to: str) -> bool:
    return bool(_account_links(page, to))


def _account_links(page: Page, to: str) -> list[ElementHandle]:
    wording = re.compile(_ACCOUNT_LINKS[to])
    found = []
    for link in page.locator(_LINKS).element_handles():
        with contextlib.suppress(Error, ValueError):  # the page can redraw meanwhile
            if not wording.fullmatch(_wording(link)) or not link.is_visible():
                continue
            address = link.evaluate("el => el.closest('a[href]')?.href || ''")
            if not address.startswith("http") or _main(address) == _main(page.url):
                found.append(link)
    return found


def type_code(page: Page, first: ElementHandle, code: str) -> None:
    """Type an emailed code key by key, for boxes whose script only listens to the keyboard.

    Only letters and digits, since a key such as Enter could send a form.
    """
    if not (code.isascii() and code.isalnum()):
        raise ValueError("A code has only letters and digits.")
    first.focus()
    page.keyboard.type(code, delay=KEY_PAUSE_MS)  # the script moves on to the next box


def accept_terms(box: ElementHandle) -> bool:
    """Tick the box that an account needs. Only after the user allowed creating accounts."""
    return tick_for_user(box)


def tick_for_user(box: ElementHandle) -> bool:
    """Tick a box which the user just ticked themself, on the phone or in the dashboard."""
    if box.evaluate("el => el.type !== 'checkbox'"):
        raise UnsafeClickError("Not a checkbox")
    try:
        box.check(timeout=CLICK_WAIT_MS)
    except Error:  # drawn by its label, whose middle can be a link to the terms
        box.evaluate("el => { if (!el.checked) el.click(); }")
    return box.is_checked()


def accept_terms_in_window(page: Page) -> bool:
    """The same where the terms open in a window. Returns whether there was nothing or it worked."""
    for link in page.locator("a, button, [role=button]").element_handles():
        if not _READ_AND_ACCEPT.fullmatch(_wording(link)) or not link.is_visible():
            continue
        with contextlib.suppress(Error):
            link.click(timeout=CLICK_WAIT_MS)
            page.wait_for_selector("[role=dialog] button", timeout=WINDOW_WAIT_MS)
        for window in page.locator("[role=dialog]").element_handles():
            if not window.is_visible() or not window.evaluate(_IS_ABOUT_TERMS):
                continue
            for button in window.query_selector_all("button, [role=button]"):
                if _ACCEPT.fullmatch(_wording(button)) and button.is_visible():
                    with submissions_blocked(page):  # it only closes the window
                        button.click(timeout=CLICK_WAIT_MS)
                    return True
        return False
    return True


def _wording(button: ElementHandle) -> str:
    text: str = button.evaluate(
        "el => (el.innerText || el.value || el.getAttribute('aria-label') || '').trim()"
    )
    return normalise(text)


def _main(url: str) -> str:
    return main_domain(employer_host(url))


def open_list(opener: ElementHandle) -> None:
    """Open a list by clicking its search box, or the button that shows what is picked."""
    if not any(opener.evaluate(w) for w in (_IS_SEARCH_BOX, _IS_LIST_BUTTON, _IS_WORKDAY_SEARCH)):
        raise UnsafeClickError("Not a list")
    opener.click()


def search_list(box: ElementHandle) -> None:
    """Look up what was typed, in a field that waits for Enter."""
    if not box.evaluate(_IS_WORKDAY_SEARCH):
        raise UnsafeClickError("Does not wait for Enter")
    box.press("Enter")


def close_list(opener: ElementHandle) -> None:
    """Close a list that was opened with a button, without picking anything."""
    if not opener.evaluate(_IS_LIST_BUTTON):
        raise UnsafeClickError("Not a list")
    opener.press("Escape")


def leave_list(box: ElementHandle) -> None:
    """Close the list of a search box that stays open after a choice."""
    if not box.evaluate(_IS_SEARCH_BOX) and not box.evaluate(_IS_WORKDAY_SEARCH):
        raise UnsafeClickError("Not a list")
    box.press("Escape")


def choose_option(option: ElementHandle) -> None:
    """Pick an entry in an open list. Raises Error if the site has just drawn the list anew."""
    if not option.evaluate("el => el.isConnected"):
        raise Error("The list was drawn anew")
    if not option.evaluate(_IS_PLAIN_OPTION):
        raise UnsafeClickError("Not a list option")
    option.click()


def remove_entry(button: ElementHandle) -> None:
    """Take one entry out of a field that holds several."""
    about = button.evaluate(_REMOVER)
    text = normalise(about["text"]) or "x"  # a cross is no word
    is_risky = about["leads"] or not about["isButton"] or _NO_ENTRY.search(text)
    if is_risky or not _REMOVES.fullmatch(text):
        raise UnsafeClickError("Does not remove an entry")
    button.click(timeout=CLICK_WAIT_MS)


def set_works_there(box: ElementHandle, wording: str, *, is_true: bool) -> None:
    """Tick or untick "I currently work here" of a job in the user's history."""
    is_box = box.evaluate("el => el.type === 'checkbox'")
    if not is_box or not _WORKS_HERE.fullmatch(normalise(wording)):
        raise UnsafeClickError("Not about a current job")
    try:
        box.set_checked(is_true, timeout=CLICK_WAIT_MS)
    except Error:  # drawn by its label
        box.evaluate("(el, wanted) => { if (el.checked !== wanted) el.click(); }", is_true)


def add_job(page: Page, *, is_first: bool = False) -> bool:
    """Open fields for one more job in the user's history. Returns whether there was a button.

    With `is_first`, no fields for a job are open yet, so the part must be about jobs only.

    A button that only says "Add" counts below a heading about work experience. Accenture's one is
    off until the job before is complete, and stands in the form without saying that it does not
    send it. So forms are kept from being sent meanwhile.
    """
    button = _job_adder(page, is_first=is_first)
    if button is None:
        return False
    with contextlib.suppress(Error), submissions_blocked(page):
        button.click(timeout=CLICK_WAIT_MS)  # waits until it is on
        return True
    return False


def can_add_job(page: Page) -> bool:
    """Whether the page has a button for one more job, also while that is off."""
    return _job_adder(page, is_first=False) is not None


def _job_adder(page: Page, *, is_first: bool) -> ElementHandle | None:
    for button in reversed(page.locator(f"{_BUTTONS}, {_PLAIN_LINKS}").element_handles()):
        with contextlib.suppress(Error):  # redrawn meanwhile
            about = button.evaluate(_DESCRIBE_BUTTON)
            text = normalise(about["texts"][0]).strip("+ ") or normalise(about["hints"][0])
            if not _ADDS_JOB.fullmatch(text):
                continue
            names_job = bool(_ABOUT_JOBS.search(text)) or "organi" in text or "company" in text
            heading = normalise(button.evaluate(_HEADING_ABOVE))
            if is_first:
                is_meant = _JOBS_ONLY.fullmatch(heading) is not None
            else:
                is_meant = names_job or bool(_ABOUT_JOBS.search(heading))
            if is_meant and button.is_visible():
                return button
    return None


def open_calendar(opener: ElementHandle) -> None:
    """Open the calendar of a date that cannot be typed."""
    if not opener.evaluate(_IS_CALENDAR):
        raise UnsafeClickError("Not a calendar")
    opener.click(timeout=CLICK_WAIT_MS)


def close_calendar(cell: ElementHandle) -> None:
    """Close an open calendar without picking anything."""
    if not cell.evaluate(_IS_CALENDAR_CELL):
        raise UnsafeClickError("Not part of a calendar")
    cell.press("Escape")


def press_in_calendar(cell: ElementHandle) -> None:
    """Pick a year or month, or turn the page, in an open calendar."""
    if not cell.evaluate(_IS_CALENDAR_CELL):
        raise UnsafeClickError("Not part of a calendar")
    cell.click(timeout=CLICK_WAIT_MS)


def press_choice(button: ElementHandle) -> None:
    """Press the Yes or No that answers a question, unless it already is."""
    if not button.evaluate(_IS_CHOICE):
        raise UnsafeClickError("Not a choice")
    if button.get_attribute("aria-pressed") != "true":
        button.click()


@contextlib.contextmanager
def submissions_blocked(page: Page) -> Iterator[None]:
    """A second safety net: stop any form from being sent while the automation is working."""
    _in_every_frame(page, _BLOCK)
    try:
        yield
    finally:
        _in_every_frame(page, _UNBLOCK)


def _is_next_step(button: ElementHandle) -> bool:
    about = button.evaluate(_DESCRIBE_BUTTON)
    if about["submits"] or any(normalise(text) not in _NEXT_STEP for text in about["texts"]):
        return False
    return not any(_FINAL.search(normalise(hint)) for hint in about["hints"])


def _in_every_frame(page: Page, script: str) -> None:
    for frame in page.frames:
        # A frame can disappear at any moment, and then it cannot send anything either.
        with contextlib.suppress(Error):
            frame.evaluate(script)
