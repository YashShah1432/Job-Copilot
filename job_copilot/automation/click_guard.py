"""The only place that clicks. It never clicks anything that could submit an application."""

import contextlib
import re
from collections.abc import Iterator

from playwright.sync_api import ElementHandle, Error, Page

from job_copilot.core.text import normalise

# The full wording must match. Anything else is left to the user.
_NEXT_STEP = frozenset(
    ("next", "next step", "continue", "save continue", "save and continue", "save next")
    + ("save and next", "review")
)
_FINAL = re.compile(r"\b(?:submit|apply|send|finish|complete|confirm|pay|post)\b")

_DESCRIBE_BUTTON = """el => ({
  texts: [el.innerText || el.value || ''],
  hints: [el.getAttribute('aria-label') || '', el.title || '', el.id || '', el.name || ''],
  submits: Boolean(el.form) && el.type === 'submit',
})"""
_IS_PLAIN_OPTION = """el => el.getAttribute('role') === 'option'
  && !el.closest('button, a, input, [role=button], [role=link]')"""
_IS_SEARCH_BOX = """el => el.matches('input[role=combobox]')
  && ['text', 'search'].includes(el.type) && !el.closest('button, a, [role=button], [role=link]')"""
_IS_LIST_BUTTON = "el => el.matches('button[type=button][aria-haspopup=listbox]')"
_BLOCK = """() => {
  window.__jobCopilotBlock = e => { e.preventDefault(); e.stopImmediatePropagation(); };
  window.addEventListener('submit', window.__jobCopilotBlock, true);
}"""
_UNBLOCK = "() => window.removeEventListener('submit', window.__jobCopilotBlock, true)"


class UnsafeClickError(Exception):
    """The automation tried to click something that is not on the allowlist."""


def click_next(page: Page, *, in_dialog: bool = False) -> bool:
    """Go to the form's next step. Returns False if there is not exactly one safe button."""
    scope = page.locator("[role=dialog], [aria-modal=true], dialog") if in_dialog else page
    buttons = scope.locator("button, input[type=button], [role=button]:not(a)").element_handles()
    safe = [b for b in buttons if b.is_visible() and b.is_enabled() and _is_next_step(b)]
    if len(safe) != 1:
        return False
    safe[0].click()
    return True


def open_list(opener: ElementHandle) -> None:
    """Open a list by clicking its search box, or the button that shows what is picked."""
    if not opener.evaluate(_IS_SEARCH_BOX) and not opener.evaluate(_IS_LIST_BUTTON):
        raise UnsafeClickError("Not a list")
    opener.click()


def close_list(opener: ElementHandle) -> None:
    """Close a list that was opened with a button, without picking anything."""
    if not opener.evaluate(_IS_LIST_BUTTON):
        raise UnsafeClickError("Not a list")
    opener.press("Escape")


def choose_option(option: ElementHandle) -> None:
    """Pick an entry in an open list."""
    if not option.evaluate(_IS_PLAIN_OPTION):
        raise UnsafeClickError("Not a list option")
    option.click()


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
