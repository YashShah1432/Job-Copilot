"""JobCopilot's own window, which shows the dashboard. Without it, the system browser does."""

import logging
import sys
from collections.abc import Callable
from types import ModuleType

TITLE = "JobCopilot"
_CLOSE_WHILE_WORKING = (
    "JobCopilot is still working. If you close it now, the work stops and the browser window it"
    " opened is closed. Nothing is submitted.\n\nClose it anyway?"
)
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


class Window:
    def __init__(self, library: ModuleType, address: str, is_working: Callable[[], bool]) -> None:
        self._library = library
        library.settings["ALLOW_DOWNLOADS"] = True
        library.settings["ALLOW_FILE_URLS"] = False
        self._window = library.create_window(
            TITLE,
            address,
            width=1280,
            height=860,
            min_size=(900, 600),
            text_select=True,
            background_color="#10173a",  # the page's own, so that nothing flashes white
        )
        self._is_working = is_working
        self._minimised = False
        events = self._window.events
        events.closing += self._before_closing
        events.minimized += lambda: self._remember(minimised=True)
        events.restored += lambda: self._remember(minimised=False)
        events.maximized += lambda: self._remember(minimised=False)

    def run(self) -> None:
        """Show the window until it is closed. Only works in the main thread."""
        self._library.start(localization={"global.quitConfirmation": _CLOSE_WHILE_WORKING})

    def show(self) -> None:
        """Bring the window to the front."""
        if self._minimised:
            self._window.restore()
        self._window.on_top = True
        self._window.on_top = False

    def close(self) -> None:
        self._window.destroy()

    def _before_closing(self) -> None:
        self._window.confirm_close = self._is_working()

    def _remember(self, *, minimised: bool) -> None:
        self._minimised = minimised
