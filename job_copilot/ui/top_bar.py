"""The bar at the top of JobCopilot's window: logo, name, and the buttons of a window.

Windows draws its own one, only 23 pixels high in a window that fills the screen, and has no setting
for that. This one is as high as in a web browser. It is no part of the page, so the window can
be closed while a dialog is open or the page does not answer.
"""

import ctypes
import importlib
from collections.abc import Callable
from ctypes import wintypes
from typing import Any, Literal

type Look = Literal["night", "day"]

HEIGHT = 40  # pixels on a screen that does not enlarge anything
_BUTTON_WIDTH = 46
_LOGO = 20
# Background, text, and a button under the mouse
_COLOURS = {"night": ("#081223", "#e6edfa", "#1d2a42"), "day": ("#d3e1f5", "#14213a", "#b9cce8")}
_CLOSES = ("#c42b1c", "#ffffff")
_SIGNS = {"minimise": "\ue921", "fill": "\ue922", "shrink": "\ue923", "close": "\ue8bb"}
_SIGN_FONTS = ("Segoe Fluent Icons", "Segoe MDL2 Assets")  # Windows 11 and 10

_EDGE = 6  # where the mouse changes the height instead of moving the window

# Names and numbers of Windows
_FRAME_CHANGED = 0x0001 | 0x0002 | 0x0004 | 0x0010 | 0x0020  # and keep size, place and order
_SIZES_FRAME, _IS_DESTROYED = 0x0083, 0x0082
_PRESSED_IN_FRAME, _ON_CAPTION, _ON_TOP_EDGE, _WINDOW_MENU = 0x00A1, 2, 12, 0x0313
_FRAME_HEIGHT, _FRAME_PADDING = 33, 92
_ASKS_TASKBAR, _HIDES_ITSELF = 4, 1
_Handler = ctypes.WINFUNCTYPE(
    ctypes.c_ssize_t,
    wintypes.HWND,
    wintypes.UINT,
    ctypes.c_size_t,
    ctypes.c_ssize_t,
    ctypes.c_size_t,
    ctypes.c_size_t,
)


class TopBar:
    """Put into a window of Windows Forms, by the thread that shows the window."""

    def __init__(self, form: Any, look: Look) -> None:
        self._forms: Any = importlib.import_module("System.Windows.Forms")
        self._drawing: Any = importlib.import_module("System.Drawing")
        self._form = form
        self._window = form.Handle.ToInt32()
        self._dpi = ctypes.windll.user32.GetDpiForWindow(self._window)
        self._scale = self._dpi / 96
        self._colours = _COLOURS[look]
        self._bar = self._forms.Panel()
        self._bar.Height = self._pixels(HEIGHT)
        self._bar.Dock = self._forms.DockStyle.Top
        self._title = self._label(form.Text, "Segoe UI", 12, self._forms.DockStyle.Fill)
        self._title.TextAlign = self._drawing.ContentAlignment.MiddleLeft
        logo = self._logo()
        # The one that is added last gets its place first, so Close is at the very right.
        self._bar.Controls.Add(self._title)
        self._bar.Controls.Add(logo)
        self._buttons = [
            self._button("Minimize", "minimise", self._minimise),
            self._button("Maximize", "fill", self._switch_size),
            self._button("Close", "close", form.Close),
        ]
        for handle in (self._title, logo):
            handle.MouseDown += self._on_press
            handle.MouseUp += self._on_release
            handle.MouseMove += self._on_move
        self.paint(look)
        form.Controls.Add(self._bar)
        self._take_away_old_bar()
        form.Resize += lambda *_: self._show_size()
        self._show_size()

    def paint_soon(self, look: Look) -> None:
        """From any thread. Only the one that shows the window may change it."""
        action = importlib.import_module("System").Action
        self._form.BeginInvoke(action(lambda: self.paint(look)))

    def paint(self, look: Look) -> None:
        self._colours = _COLOURS[look]
        for part in (self._bar, *self._bar.Controls):
            part.BackColor, part.ForeColor = map(self._colour, self._colours[:2])

    def _pixels(self, size: int) -> int:
        return int(size * self._scale + 0.5)

    def _colour(self, name: str) -> Any:
        return self._drawing.ColorTranslator.FromHtml(name)

    def _label(self, text: str, font: str, size: int, dock: Any) -> Any:
        label = self._forms.Label()
        label.Text = text
        unit = self._drawing.GraphicsUnit.Pixel
        style = self._drawing.FontStyle.Regular
        label.Font = self._drawing.Font(font, float(self._pixels(size)), style, unit)
        label.Dock = dock
        return label

    def _logo(self) -> Any:
        logo = self._forms.PictureBox()
        side = self._pixels(_LOGO)
        logo.Image = self._drawing.Bitmap(self._form.Icon.ToBitmap(), side, side)
        logo.SizeMode = self._forms.PictureBoxSizeMode.CenterImage
        logo.Width = side + 2 * self._pixels(10)
        logo.Dock = self._forms.DockStyle.Left
        return logo

    def _button(self, name: str, sign: str, press: Callable[[], object]) -> Any:
        fonts = {family.Name for family in self._drawing.FontFamily.Families}
        font = next((font for font in _SIGN_FONTS if font in fonts), _SIGN_FONTS[-1])
        button = self._label(_SIGNS[sign], font, 10, self._forms.DockStyle.Right)
        button.Width = self._pixels(_BUTTON_WIDTH)
        button.TextAlign = self._drawing.ContentAlignment.MiddleCenter
        button.AccessibleName = name
        button.AccessibleRole = self._forms.AccessibleRole.PushButton

        def colour(*, is_under_mouse: bool) -> None:
            back, text, lit = self._colours
            if is_under_mouse:
                back, text = _CLOSES if sign == "close" else (lit, text)
            button.BackColor, button.ForeColor = self._colour(back), self._colour(text)

        button.MouseEnter += lambda *_: colour(is_under_mouse=True)
        button.MouseLeave += lambda *_: colour(is_under_mouse=False)
        button.Click += lambda *_: press()
        self._bar.Controls.Add(button)
        return button

    def _take_away_old_bar(self) -> None:
        """Use its place too. The rest of the frame stays, for changing the size and for the ways
        in which Windows arranges windows."""
        controls = ctypes.windll.comctl32
        controls.DefSubclassProc.restype = ctypes.c_ssize_t
        controls.DefSubclassProc.argtypes = [
            wintypes.HWND,
            wintypes.UINT,
            ctypes.c_size_t,
            ctypes.c_ssize_t,
        ]
        self._handler = _Handler(self._on_message)  # kept as long as the window uses it
        controls.SetWindowSubclass.argtypes = [
            wintypes.HWND,
            _Handler,
            ctypes.c_size_t,
            ctypes.c_size_t,
        ]
        controls.RemoveWindowSubclass.argtypes = [wintypes.HWND, _Handler, ctypes.c_size_t]
        controls.SetWindowSubclass(self._window, self._handler, 1, 0)
        state = self._form.WindowState
        ctypes.windll.user32.SetWindowPos(self._window, 0, 0, 0, 0, 0, _FRAME_CHANGED)
        self._form.WindowState = state  # a window not shown yet forgets that it is to be full

    def _on_message(
        self, window: int, message: int, first: int, second: int, _: int, __: int
    ) -> int:
        controls, user = ctypes.windll.comctl32, ctypes.windll.user32
        if message == _IS_DESTROYED:
            controls.RemoveWindowSubclass(window, self._handler, 1)
        if message != _SIZES_FRAME or not first:
            return int(controls.DefSubclassProc(window, message, first, second))
        inside = ctypes.cast(second, ctypes.POINTER(wintypes.RECT)).contents
        top = inside.top
        controls.DefSubclassProc(window, message, first, second)
        inside.top = top
        if user.IsZoomed(window):
            # Its frame lies outside of the screen then.
            for size in (_FRAME_HEIGHT, _FRAME_PADDING):
                inside.top += user.GetSystemMetricsForDpi(size, self._dpi)
            if _taskbar_hides():
                inside.bottom -= 2  # or the mouse could not call it
        return 0

    @property
    def _is_full(self) -> bool:
        return bool(self._form.WindowState == self._forms.FormWindowState.Maximized)

    def _show_size(self) -> None:
        _, size, _ = self._buttons
        size.Text = _SIGNS["shrink" if self._is_full else "fill"]
        size.AccessibleName = "Restore" if self._is_full else "Maximize"
        if self._form.WindowState != self._forms.FormWindowState.Normal:
            self._leave_size_to_windows()

    def _leave_size_to_windows(self) -> None:
        """Windows Forms would add the height of the old bar each time the window comes back."""
        flags = importlib.import_module("System.Reflection").BindingFlags
        kind = importlib.import_module("clr").GetClrType(self._forms.Form)
        name = "restoredWindowBoundsSpecified"
        if remembered := kind.GetField(name, flags.Instance | flags.NonPublic):
            remembered.SetValue(self._form, getattr(self._forms.BoundsSpecified, "None"))

    def _minimise(self) -> None:
        self._form.WindowState = self._forms.FormWindowState.Minimized

    def _switch_size(self) -> None:
        state = self._forms.FormWindowState
        self._form.WindowState = state.Normal if self._is_full else state.Maximized

    def _on_press(self, _: object, event: Any) -> None:
        if event.Button != self._forms.MouseButtons.Left:
            return
        if event.Clicks == 2:
            self._switch_size()
            return
        # From here on, Windows moves the window, also to the edges of the screen.
        user = ctypes.windll.user32
        user.ReleaseCapture()
        part = _ON_TOP_EDGE if self._is_edge(event) else _ON_CAPTION
        user.SendMessageW(self._window, _PRESSED_IN_FRAME, part, 0)

    def _on_move(self, part: Any, event: Any) -> None:
        cursors = self._forms.Cursors
        part.Cursor = cursors.SizeNS if self._is_edge(event) else cursors.Default

    def _is_edge(self, event: Any) -> bool:
        return not self._is_full and self._pixels(_EDGE) > event.Y

    def _on_release(self, _: object, event: Any) -> None:
        if event.Button == self._forms.MouseButtons.Right:
            at = self._forms.Cursor.Position
            place = (at.Y & 0xFFFF) << 16 | (at.X & 0xFFFF)
            ctypes.windll.user32.PostMessageW(self._window, _WINDOW_MENU, 0, place)


def _taskbar_hides() -> bool:
    class Answer(ctypes.Structure):
        _fields_ = (
            ("size", wintypes.DWORD),
            ("window", wintypes.HWND),
            ("message", wintypes.UINT),
            ("edge", wintypes.UINT),
            ("place", wintypes.RECT),
            ("more", wintypes.LPARAM),
        )

    answer = Answer(size=ctypes.sizeof(Answer))
    ask = ctypes.windll.shell32.SHAppBarMessage
    ask.restype = ctypes.c_size_t
    return bool(ask(_ASKS_TASKBAR, ctypes.byref(answer)) & _HIDES_ITSELF)
