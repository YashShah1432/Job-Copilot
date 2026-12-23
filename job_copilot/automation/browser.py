"""The visible browser window. It runs as itself: no stealth and no hidden mode."""

import contextlib
from collections.abc import Iterator

from playwright.sync_api import BrowserContext, Error, Page, StorageState, sync_playwright

from job_copilot.core.vault import SessionState

TIMEOUT_MS = 15_000


class BrowserError(Exception):
    """The browser cannot be used. The message is safe to show."""


class WindowClosedError(BrowserError):
    def __init__(self) -> None:
        super().__init__(
            "The browser window was closed. JobCopilot did not submit anything itself."
        )


def current_page(context: BrowserContext) -> Page:
    """The newest tab, since "Apply" may have opened a new one."""
    if not context.pages:
        raise WindowClosedError
    return context.pages[-1]


@contextlib.contextmanager
def open_browser(session: SessionState | None = None) -> Iterator[BrowserContext]:
    with sync_playwright() as playwright:
        try:
            browser = playwright.chromium.launch(headless=False, args=["--start-maximized"])
        except Error as error:
            raise BrowserError(
                "Chromium did not start. If it is missing, run: uv run playwright install chromium"
            ) from error
        state = (
            StorageState(cookies=session["cookies"], origins=session["origins"])
            if session
            else None
        )
        try:
            context = browser.new_context(storage_state=state, no_viewport=True)
            context.set_default_timeout(TIMEOUT_MS)
            # Without a listener Playwright closes a site's own "Are you sure?" boxes by itself.
            context.on("dialog", lambda _: None)
            yield context
        finally:
            # The user may have closed the window already.
            with contextlib.suppress(Error):
                browser.close()
