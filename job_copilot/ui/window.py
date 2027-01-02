"""JobCopilot's own window, which shows the dashboard. Without it, the system browser does."""

import importlib
import logging
import sys
from types import ModuleType
from typing import Any

from job_copilot.ui.top_bar import Look, TopBar

TITLE = "JobCopilot"
_SKY = {"night": "#050b16", "day": "#dfeafa"}  # the page's own, so that nothing flashes
_LOG = logging.getLogger(__name__)


def find_library() -> ModuleType | None:
    """pywebview, if this computer can show a modern page in a window."""
    if sys.platform != "win32":
        return None
    try:
        import webview
        from webview.platforms import winforms
    except Exception:  # it loads parts of Windows, which can fail in many ways
        _LOG.exception("The window cannot be used")
        return None
    # Without Edge's WebView2 it would use Internet Explorer.
    return webview if winforms.is_chromium else None


def _bring_to_front(form: Any) -> None:
    """Left to the thread that shows the window. The library's own way changes the window from here,
    which waits for that thread, while the bar at the top waits for this one."""
    if form is None:
        return

    def bring() -> None:
        form.TopMost = True
        form.TopMost = False
        form.Activate()

    form.BeginInvoke(importlib.import_module("System").Action(bring))


class Window:
    def __init__(
        self,
        library: ModuleType,
        address: str,
        look: Look = "night",
    ) -> None:
        self._library = library
        library.settings["ALLOW_DOWNLOADS"] = True
        library.settings["ALLOW_FILE_URLS"] = False
        self._window = library.create_window(
            TITLE,
            address,
            maximized=True,  # fills the screen of this computer, whatever its size
            width=1280,  # once the user makes it smaller
            height=800,
            min_size=(900, 600),
            text_select=True,
            background_color=_SKY[look],
        )
        self._minimised = False
        self._is_full = True
        self._look: Look = look
        self._bar: TopBar | None = None
        events = self._window.events
        events.before_show += self._put_bar
        events.minimized += lambda: self._remember(minimised=True, full=self._is_full)
        events.restored += lambda: self._remember(minimised=False, full=False)
        events.maximized += lambda: self._remember(minimised=False, full=True)

    def run(self) -> None:
        """Show the window until it is closed, which asks nothing. Only in the main thread."""
        self._library.start()

    def show(self) -> None:
        """Bring the window to the front."""
        if self._minimised and self._is_full:
            self._window.maximize()
        elif self._minimised:
            self._window.restore()
        _bring_to_front(self._window.native)

    def paint(self, look: Look) -> None:
        """Let the bar at the top fit to the page, which just changed its look."""
        self._look = look
        if self._bar:
            self._bar.paint_soon(look)

    def _put_bar(self) -> None:
        try:
            self._bar = TopBar(self._window.native, self._look)
        except Exception:  # parts of Windows can fail in many ways, and its own bar does as well
            _LOG.exception("The window keeps the bar of Windows")

    def close(self) -> None:
        self._window.destroy()

    def _remember(self, *, minimised: bool, full: bool) -> None:
        self._minimised = minimised
        self._is_full = full
