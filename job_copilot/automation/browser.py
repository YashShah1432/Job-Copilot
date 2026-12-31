"""The visible browser window. It runs as itself: no stealth and no hidden mode."""

import contextlib
import subprocess
import time
from collections.abc import Iterator
from pathlib import Path
from urllib.parse import urlsplit

from playwright._impl._driver import compute_driver_executable, get_driver_env
from playwright.sync_api import BrowserContext, Error, Page, StorageState, sync_playwright

from job_copilot.core.vault import SessionState
from job_copilot.packaged import NO_WINDOW

TIMEOUT_MS = 15_000
PAGE_TIMEOUT_MS = 40_000  # some companies' pages are slow
_QUESTIONS = ("geolocation", "notifications")
_MAY_SEE_LOCATION = """async () =>
  (await navigator.permissions.query({name: 'geolocation'})).state === 'granted'"""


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
        if not _is_installed(Path(playwright.chromium.executable_path)):
            _download_chromium()
        try:
            browser = playwright.chromium.launch(headless=False, args=["--start-maximized"])
        except Error as error:
            raise BrowserError(
                "The browser did not start. Close other programs or restart the computer, "
                "then try again."
            ) from error
        state = (
            StorageState(cookies=session["cookies"], origins=session["origins"])
            if session
            else None
        )
        try:
            context = browser.new_context(storage_state=state, no_viewport=True)
            context.set_default_timeout(TIMEOUT_MS)
            context.set_default_navigation_timeout(PAGE_TIMEOUT_MS)
            # Without a listener Playwright closes a site's own "Are you sure?" boxes by itself.
            context.on("dialog", lambda _: None)
            refuse_questions(context)
            yield context
        finally:
            # The user may have closed the window already.
            with contextlib.suppress(Error):
                browser.close()


def refuse_questions(context: BrowserContext) -> None:
    """Answer the browser's own questions with no, such as whether a site may see the location.

    Otherwise they stay open over the page, and the site waits for the answer.
    """
    with contextlib.suppress(Error):  # then the user answers them
        for name in _QUESTIONS:
            _permit(context, name, "denied")


def allow_location(page: Page) -> bool:
    """Let this site see the location while the window is open. Returns whether that is new."""
    if page.evaluate(_MAY_SEE_LOCATION):
        return False
    parts = urlsplit(page.url)
    _permit(page.context, "geolocation", "granted", f"{parts.scheme}://{parts.netloc}")
    return bool(page.evaluate(_MAY_SEE_LOCATION))


def _permit(context: BrowserContext, name: str, setting: str, origin: str | None = None) -> None:
    """Playwright's own way to do this would change all the other permissions too."""
    if context.browser is None:
        return
    is_empty = not context.pages
    page = context.new_page() if is_empty else context.pages[0]
    session = context.new_cdp_session(page)
    owner = session.send("Target.getTargetInfo")["targetInfo"]["browserContextId"]
    asked = {"permission": {"name": name}, "setting": setting, "browserContextId": owner}
    # Stays open, because the browser forgets the answer when this ends.
    browser = context.browser.new_browser_cdp_session()
    browser.send("Browser.setPermission", asked | ({"origin": origin} if origin else {}))
    session.detach()
    if is_empty:
        page.close()


def _is_installed(chromium: Path) -> bool:
    # Playwright leaves this file when it is done. Without it, a download was broken off.
    return chromium.exists() and (chromium.parents[1] / "INSTALLATION_COMPLETE").exists()


def _download_chromium() -> None:
    """Get the browser that belongs to this version of Playwright, from Playwright's own server."""
    from job_copilot.console import console, say  # it needs this module too

    say("Downloading the browser that JobCopilot works in. This is needed once, for a few minutes.")
    process = subprocess.Popen(  # noqa: S603 - fixed arguments
        [*compute_driver_executable(), "install", "--no-shell", "chromium"],
        env=get_driver_env(),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=NO_WINDOW,
    )
    try:
        while process.poll() is None:
            console().check()  # ends this if the user pressed Stop
            time.sleep(0.5)
    finally:
        process.kill()
    if process.returncode != 0:
        raise BrowserError(
            "The browser could not be downloaded. Check your internet connection and try again."
        )
    say("The browser is ready.")
