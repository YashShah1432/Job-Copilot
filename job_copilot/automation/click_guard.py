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


def open_list(search_box: ElementHandle) -> None:
    """Open a searchable list by clicking its text box."""
    if not search_box.evaluate(_IS_SEARCH_BOX):
        raise UnsafeClickError("Not a searchable list")
    search_box.click()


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
