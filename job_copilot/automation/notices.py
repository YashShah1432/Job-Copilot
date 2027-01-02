"""Cookie notices and other windows that a site shows by itself. Decides; the click guard presses.

Cookies are refused where that is possible. They are accepted only where a site offers nothing else.
"""

import contextlib
import re
import time
from collections.abc import Iterable
from dataclasses import dataclass
from urllib.parse import urlsplit

from playwright.sync_api import ElementHandle, Error, Frame, JSHandle, Page

from job_copilot.automation.browser import allow_location
from job_copilot.automation.click_guard import (
    ASKS_CONSENT,
    MAX_NOTICE,
    NOTICE_BUTTONS,
    UnsafeClickError,
    press_notice_button,
    shows_final_button,
    switch_off_cookies,
)
from job_copilot.console import say
from job_copilot.core.job_url import PORTAL_DOMAINS, identify_site
from job_copilot.core.text import normalise

# How long the settings behind "Manage cookies" take to open.
PANEL_WAIT_MS = 3000
LOOK_MS = 250
MAX_POPUP = 2500  # characters; a longer text is the page itself
MAX_POPUP_FIELDS = 2

# Services that show their notice in a frame of its own.
_CONSENT_FRAME = re.compile(
    r"trustarc|truste\.|onetrust|cookiebot|usercentrics|didomi|privacy-(?:mgmt|center)|sp_message"
    r"|consent|cookie",
    re.IGNORECASE,
)
_HELPERS = r"""
  const all = [], roots = [document];
  while (roots.length) for (const e of roots.pop().querySelectorAll('*')) {
    all.push(e);
    if (e.shadowRoot) roots.push(e.shadowRoot);
  }
  const up = e => e.parentElement || e.getRootNode().host || null;
  const shown = e => {
    const box = e.getBoundingClientRect();
    return box.width > 3 && box.height > 3 && box.right > 0 && box.left < innerWidth
      && e.checkVisibility({visibilityProperty: true, opacityProperty: true});
  };
  const isPage = e => !e || e === document.body || e === document.documentElement;
  const typed = 'input:not([type]), input[type=text], input[type=email], input[type=tel],'
    + ' input[type=number], input[type=password], input[type=file], textarea, select';
  const name = e => {
    const text = (e.innerText || e.value || '').trim();
    if (/^[x\u00d7\u2715\u2716\u2573\u274c]$/i.test(text)) return 'close';
    const label = (e.getAttribute('aria-label') || e.title || '').trim();
    return text || label || (/(^|[-_ ])close/i.test(`${e.id} ${e.getAttribute('class')}`)
      ? 'close' : '');
  };
  const choices = 'input[type=checkbox], input[type=radio], [role=checkbox], [role=radio],'
    + ' [role=switch], [role=combobox], [contenteditable=true], iframe';
  const buttons = 'button, [role=button], a, input[type=button]';
  const isLink = e => e.matches('a[href]') && !/^(#|javascript:)/i.test(e.getAttribute('href'));
  const sends = e => Boolean(e.form) && e.type === 'submit';
"""
# Every button that stands in a notice about cookies, together with the outermost box of the notice.
_COOKIE_BUTTONS = (
    "limit => {"
    + _HELPERS
    + r"""
  const isMarked = e => ['fixed', 'sticky'].includes(getComputedStyle(e).position)
    || e.matches('[role=dialog], [role=alertdialog], [aria-modal=true], dialog')
    || /cookie|consent|onetrust|truste|gdpr/i.test(`${e.id} ${e.getAttribute('class')}`);
  const noticeOf = button => {
    let box = button;
    while (!isPage(box) && !(box.innerText?.length > 60 && /\bcookies?\b/i.test(box.innerText)))
      box = up(box);
    if (isPage(box) || box.innerText.length > limit) return null;
    for (let outer = up(box); !isPage(outer); outer = up(outer))
      if (isMarked(outer) && (outer.innerText || '').length <= limit) box = outer;
    return [...box.querySelectorAll(typed)].some(shown) ? null : box;
  };
  const elements = [], about = [], boxes = [];
  for (const button of all) {
    if (!button.matches(buttons) || !shown(button) || sends(button) || isLink(button)) continue;
    const text = name(button);
    if (!text || text.length > 60) continue;
    const box = noticeOf(button);
    if (!box) continue;
    if (!boxes.includes(box)) boxes.push(box);
    elements.push(button);
    about.push([text, boxes.indexOf(box)]);
  }
  return {elements, about, boxes};
}"""
)
# Windows over the page, apart from those that are the page itself.
_POPUPS = (
    "() => {"
    + _HELPERS
    + r"""
  const covers = e => {
    if (getComputedStyle(e).position !== 'fixed') return false;
    const box = e.getBoundingClientRect(), [x, y] = [innerWidth / 2, innerHeight / 2];
    return box.left < x && box.right > x && box.top < y && box.bottom > y;
  };
  const isWindow = e => e.matches('[role=dialog], [role=alertdialog], [aria-modal=true],'
    + ' dialog[open]') || (covers(e) && !e.querySelector('main, header, nav, h1'));
  const found = all.filter(e => !isPage(e) && isWindow(e) && shown(e));
  const elements = [], about = [], windows = found.filter(
    e => !found.some(other => other !== e && other.contains(e)));
  const texts = windows.map((box, number) => {
    for (const button of box.querySelectorAll(buttons)) {
      if (!shown(button) || isLink(button)) continue;
      elements.push(button);
      about.push([name(button), number, sends(button)]);
    }
    const fields = [...box.querySelectorAll(typed)].filter(shown);
    const isPrivate = box.querySelector('input[type=password], input[type=file], textarea');
    const asks = [...box.querySelectorAll(choices)].some(shown);
    return [box.innerText || '', isPrivate ? 99 : fields.length, fields.length > 0 || asks];
  });
  return {elements, about, texts};
}"""
)
# What a site puts in the way for its own sake.
_IN_THE_WAY = re.compile(
    r"\b(?:job alerts?|newsletters?|subscribe|talent (?:community|network|pool)|feedback|surveys?"
    r"|rate (?:us|your|this)|stay (?:connected|informed|updated|up to date|in touch)"
    r"|(?:never|don t) miss|notifications?|(?:download|get|install|try) (?:our|the) app"
    r"|(?:your|share|use|access|current|detect\w*) (?:\w+ ){0,3}location"
    r"|(?:choose|select|change|pick) (?:your |a )?(?:country|region|language|location)"
    r"|webinars?|fraud\w*|scams?|beware|chat ?bot|virtual assistant|take a (?:quick )?tour)\b"
)
# What belongs to applying or to the account. The user or another part deals with it.
_APPLYING = (
    r"appl(?:y|ying|ication\w*)|submit\w*|resumes?|cv|password|verif\w+|code|session|unsaved"
    r"|discard|leave|delete|withdraw|captcha|robot"
)
_IS_APPLYING = re.compile(rf"\b(?:{_APPLYING})\b")
_IS_NEEDED = re.compile(rf"\b(?:{_APPLYING}|(?:log|sign) ?(?:in|up|out)|register)\b")
_NEEDS_AGREEMENT = re.compile(r"\b(?:agree|accept|consent|terms|declare|certify|confirm)\b")
# Words of a card that the user has to see: what sends, ends or loses something, or went wrong.
_MATTERS = re.compile(
    r"\b(?:submi\w*|send\w*|sent|sign\w*|log ?(?:in|out)|final\w*|finish\w*|completed|is complete"
    r"|pay\w*|fees?|delet\w*|remov\w*|discard\w*|withdraw\w*|cancel\w*|leav(?:e|ing)|los(?:e|t|ing)"
    r"|overwrit\w*|replac\w*|unsaved|password|otp|code|captcha|robot|human|errors?|fail\w*|invalid"
    r"|incorrect|wrong|missing|mandatory|required|requires|must|unable|cannot|can t|could ?n t"
    r"|not (?:able|found|available|eligible|allowed|possible)|sorry|unfortunately|expir\w*|ended"
    r"|closed|already appl\w*|thank(?:s| you) for (?:appl\w*|your application)|received|declar\w*"
    r"|certif\w*|aadhaar|pan)\b"
)
# A card with which the user declares that what was filled in is right, and nothing else.
_DECLARES = re.compile(
    r"\b(?:agree|declare|certify|confirm|acknowledge)\b(?: \w+){0,4} (?:information|details|data)\b"
    r"(?: \w+){0,8} (?:complete|accurate|correct|true)\b"
)
_MORE_THAN_THAT = re.compile(
    r"\b(?:submi\w*|send\w*|sent|terms|conditions|privacy|polic(?:y|ies)|consent\w*|accept\w*"
    r"|shar(?:e|ed|ing)|process\w*|third part\w*|background|verification|contract|legal\w*|pay\w*"
    r"|fees?|bond|salary|offer|final\w*|delet\w*|los(?:e|t|ing)|errors?|missing|aadhaar|pan)\b"
)
_SENDS_OR_AGREES = re.compile(r"\b(?:submi\w*|agree\w*|accept\w*|consent\w*|terms|pay\w*)\b")
_NEEDS_LOCATION = re.compile(
    r"\b(?:enable|allow|turn on|switch on|share|grant|provide|permit)\b(?: \w+){0,5} location\b"
    r"(?: \w+){0,6} (?:to|before|in order to) (?:\w+ )?"
    r"(?:continue|proceed|apply|use|view|see|access)\b"
    r"|\blocation (?:access|permissions?|services?|sharing) (?:is|are|has been|have been|was)"
    r" (?:required|needed|mandatory|disabled|blocked|denied|turned off|off)\b"
    r"|\b(?:needs?|requires?) (?:access to )?your (?:\w+ )?location\b"
)


@dataclass(frozen=True)
class _Button:
    element: ElementHandle
    wording: str
    box: int
    # Stands in a form, and sends it unless a script of the page does something else.
    sends: bool = False


def close_notices(page: Page, *, is_new: bool = False) -> bool:
    """Clear away what a site laid over its page. Returns whether something was pressed.

    With `is_new`, nothing was pressed on the page yet, so a window cannot be part of applying.
    """
    # On a portal the user is logged in and decides about all but the cookies themselves.
    is_portal = identify_site(page.url) in PORTAL_DOMAINS
    was_pressed = _answer_cookies(page, may_accept=not is_portal)
    if not is_portal:
        was_pressed = _close_popups(page, is_new=is_new) or was_pressed
    return was_pressed


def wait_for_notices(page: Page, milliseconds: int) -> None:
    """Like `close_notices` on a page that was just opened, since a notice often comes late."""
    deadline = time.monotonic() + milliseconds / 1000
    while not close_notices(page, is_new=True) and time.monotonic() < deadline:
        page.wait_for_timeout(LOOK_MS)


def give_location(page: Page) -> bool:
    """Let a site know where the user is, if it does not go on without that.

    The browser refuses this everywhere else. Holds for this site and this window only.
    """
    with contextlib.suppress(Error):
        text = normalise(page.locator("body").inner_text())
        if not _NEEDS_LOCATION.search(text) or not allow_location(page):
            return False
        host = urlsplit(page.url).hostname
        say(f"{host} does not go on without your location, so it may see it in this window only.")
        page.reload(wait_until="domcontentloaded")
        return True
    return False


def _answer_cookies(page: Page, *, may_accept: bool) -> bool:
    was_pressed = False
    for frame in page.frames:
        if frame != page.main_frame and not _CONSENT_FRAME.search(frame.url):
            continue
        with contextlib.suppress(Error):  # closing a notice can remove the frame
            buttons, _ = _cookie_buttons(frame)
            for number in dict.fromkeys(button.box for button in buttons):
                notice = [button for button in buttons if button.box == number]
                was_pressed = _answer(page, notice, may_accept=may_accept) or was_pressed
    return was_pressed


def _answer(page: Page, notice: list[_Button], *, may_accept: bool) -> bool:
    if _press(notice, "refuses"):
        return True
    # Without one of these it is a text about cookies, such as the links at the end of a page.
    if not any(_says(button, "accepts") or _says(button, "got_it") for button in notice):
        return False
    if _press(notice, "settings") and _choose_least(page):
        return True
    if _press(notice, "closes") or _press(notice, "got_it"):
        return True
    if may_accept and _press(notice, "accepts"):
        say(f"{urlsplit(page.url).hostname} offers no way to refuse cookies, so they are accepted.")
        return True
    return False


def _choose_least(page: Page) -> bool:
    """In the settings of a notice: refuse everything, or switch it off and save that."""
    deadline = time.monotonic() + PANEL_WAIT_MS / 1000
    while time.monotonic() < deadline:
        page.wait_for_timeout(LOOK_MS)
        for frame in page.frames:
            if frame != page.main_frame and not _CONSENT_FRAME.search(frame.url):
                continue
            with contextlib.suppress(Error):
                buttons, boxes = _cookie_buttons(frame, limit=60_000)
                if _press(buttons, "refuses"):
                    return True
                if saves := [button for button in buttons if _says(button, "saves")]:
                    switch_off_cookies(boxes[saves[0].box])
                    if _press(saves, "saves"):
                        return True
    return False


def _cookie_buttons(frame: Frame, limit: int = 4000) -> tuple[list[_Button], list[ElementHandle]]:
    found = frame.evaluate_handle(_COOKIE_BUTTONS, limit)
    return _buttons(found), _elements(found.get_property("boxes"))


def _close_popups(page: Page, *, is_new: bool) -> bool:
    was_pressed = False
    with contextlib.suppress(Error):  # the page can redraw meanwhile
        found = page.evaluate_handle(_POPUPS)
        buttons = _buttons(found)
        for number, (shown, fields, asks) in enumerate(found.get_property("texts").json_value()):
            text = normalise(shown)
            is_in_the_way = bool(_IN_THE_WAY.search(text))
            if fields > MAX_POPUP_FIELDS or len(shown) > MAX_POPUP or not text:
                continue
            is_card = not asks and not is_new and not is_in_the_way
            if is_card and _pass_card(page, [b for b in buttons if b.box == number], shown):
                was_pressed = True
                continue
            if not is_in_the_way and (not is_new or _IS_NEEDED.search(text)):
                continue
            if not is_new and _IS_APPLYING.search(text):  # a step can offer job alerts too
                continue
            inside = [b for b in buttons if b.box == number and not b.sends]
            may_agree = "?" not in shown and not fields and not _NEEDS_AGREEMENT.search(text)
            is_closed = _press(inside, "closes", page) or _press(inside, "no_thanks", page)
            is_closed = is_closed or (may_agree and _press(inside, "got_it", page))
            was_pressed = is_closed or was_pressed
    return was_pressed


def is_loading(page: Page) -> bool:
    """Whether something without any words covers the page, such as a turning circle."""
    with contextlib.suppress(Error):
        found = page.evaluate_handle(_POPUPS)
        busy = {button.box for button in _buttons(found)}
        texts = found.get_property("texts").json_value()
        return any(
            not shown.strip() and not fields and not asks and n not in busy
            for n, (shown, fields, asks) in enumerate(texts)
        )
    return False


def describe_windows(page: Page) -> str:
    """What the open windows say, for the log that tells why the user was needed."""
    with contextlib.suppress(Error):
        found = page.evaluate_handle(_POPUPS)
        buttons = _buttons(found)
        texts = found.get_property("texts").json_value()
        about = [
            f"{' '.join(shown.split())[:200]!r} with {[b.wording for b in buttons if b.box == n]}"
            for n, (shown, _, _) in enumerate(texts)
        ]
        return re.sub(r"\S*@\S*|\d+", "#", "; ".join(about))
    return ""


def _pass_card(page: Page, buttons: list[_Button], shown: str) -> bool:
    """Go on from a card that a step of an application begins with. Returns whether it was one.

    Such a card asks nothing and has one way on, as Accenture's "Please review your details". Or it
    offers to go on with what was begun. All that could send, agree to or lose something stays,
    apart from the declaration that the user's details are right.
    """
    text = normalise(shown)
    if _DECLARES.search(text) and len(text) <= MAX_NOTICE:
        return _declare(page, buttons, shown)
    if len(text) > MAX_NOTICE or _SENDS_OR_AGREES.search(text):
        return False
    begun = [button for button in buttons if _says(button, "keeps_on")]
    if len(begun) == 1:
        return _press(begun, "keeps_on", page)
    ways = [button for button in buttons if _says(button, "goes_on")]
    others = [button for button in buttons if button not in ways]
    if len(ways) != 1 or not all(not b.wording or _says(b, "closes") for b in others):
        return False
    if "?" in shown or _MATTERS.search(text) or ASKS_CONSENT.search(text):
        return False
    return _press(ways, "goes_on", page)


def _declare(page: Page, buttons: list[_Button], shown: str) -> bool:
    """Confirm that the user's details are right (user decision), if that cannot send anything."""
    ways = [button for button in buttons if _says(button, "declares")]
    others = [b.wording for b in buttons if b not in ways]
    is_known = all(re.fullmatch(r"|close|x|cancel|(?:go )?back|edit", word) for word in others)
    if len(ways) != 1 or not is_known or "?" in shown or _MORE_THAN_THAT.search(normalise(shown)):
        return False
    if shows_final_button(page) or not _press(ways, "declares", page):
        return False
    say("The site wanted to hear that your details are complete and right, so I confirmed that.")
    return True


def _buttons(found: JSHandle) -> list[_Button]:
    about = found.get_property("about").json_value()
    elements = _elements(found.get_property("elements"))
    return [
        _Button(element, normalise(text), *more)
        for element, (text, *more) in zip(elements, about, strict=True)
    ]


def _elements(items: JSHandle) -> list[ElementHandle]:
    found = (item.as_element() for item in items.get_properties().values())
    return [element for element in found if element]


def _says(button: _Button, kind: str) -> bool:
    return bool(NOTICE_BUTTONS[kind].fullmatch(button.wording))


def _press(buttons: Iterable[_Button], kind: str, page: Page | None = None) -> bool:
    """Press the first of these buttons that says this. Returns whether there was one."""
    for button in buttons:
        if _says(button, kind):
            with contextlib.suppress(Error, UnsafeClickError):
                press_notice_button(button.element, kind, button.wording, page)
                return True
    return False
