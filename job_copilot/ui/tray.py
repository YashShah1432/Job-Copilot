"""The icon near the clock, while JobCopilot works without its window."""

import importlib
from collections.abc import Callable
from typing import Any


class Tray:
    """Made by the thread that shows the window, and ended with it."""

    def __init__(self, form: Any, show: Callable[[], object], end: Callable[[], object]) -> None:
        forms: Any = importlib.import_module("System.Windows.Forms")
        self._menu = forms.ContextMenuStrip()
        self._menu.Items.Add("Open JobCopilot").Click += lambda *_: show()
        self._menu.Items.Add("End JobCopilot").Click += lambda *_: end()

        def on_click(_: object, event: Any) -> None:
            if event.Button == forms.MouseButtons.Left:
                show()

        self._icon = forms.NotifyIcon()
        self._icon.Icon = form.Icon
        self._icon.Text = "JobCopilot"
        self._icon.ContextMenuStrip = self._menu
        self._icon.MouseClick += on_click
        self._icon.Visible = True

    def remove(self) -> None:
        """Without this, Windows shows a dead icon until the mouse passes over it."""
        self._icon.Visible = False
        self._icon.Dispose()
        self._menu.Dispose()
