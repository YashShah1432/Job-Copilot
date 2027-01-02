"""The bar at the top of the window, in a real window of Windows that is never shown."""

import ctypes
import importlib
import sys
from collections.abc import Iterator
from typing import Any

import pytest

from job_copilot.ui.top_bar import HEIGHT, TopBar

if sys.platform != "win32":
    pytest.skip("Only Windows has these windows", allow_module_level=True)


@pytest.fixture
def form() -> Iterator[Any]:
    clr: Any = importlib.import_module("clr")
    clr.AddReference("System.Windows.Forms")
    clr.AddReference("System.Drawing")
    forms: Any = importlib.import_module("System.Windows.Forms")
    drawing: Any = importlib.import_module("System.Drawing")
    form = forms.Form()
    form.Text = "JobCopilot"
    form.Size = drawing.Size(1000, 700)
    form.page = forms.Panel()
    form.page.Dock = forms.DockStyle.Fill
    form.Controls.Add(form.page)
    yield form
    form.Dispose()


def _scale(form: Any) -> float:
    return float(ctypes.windll.user32.GetDpiForWindow(form.Handle.ToInt32()) / 96)


def _parts(form: Any) -> list[Any]:
    """From left to right."""
    return sorted(form.Controls[1].Controls, key=lambda part: int(part.Left))


def test_the_bar_is_as_high_as_in_a_browser_and_takes_the_place_of_the_old_one(form: Any) -> None:
    old = form.Height - form.ClientSize.Height
    TopBar(form, "night")
    form.PerformLayout()
    bar = form.Controls[1]
    assert (bar.Top, bar.Height) == (0, int(HEIGHT * _scale(form) + 0.5))
    assert form.page.Top == bar.Height
    assert form.Height - form.ClientSize.Height < old / 2  # only the frame below is left


def test_the_buttons_stand_where_everybody_looks_for_them(form: Any) -> None:
    TopBar(form, "night")
    form.PerformLayout()
    _, title, *buttons = _parts(form)
    assert title.Text == "JobCopilot"
    assert [b.AccessibleName for b in buttons] == ["Minimize", "Maximize", "Close"]
    assert buttons[-1].Right == form.Controls[1].Width


def test_the_bar_has_the_look_of_the_page(form: Any) -> None:
    bar = TopBar(form, "night")
    dark = [part.BackColor.GetBrightness() for part in _parts(form)]
    bar.paint("day")
    light = [part.BackColor.GetBrightness() for part in _parts(form)]
    assert max(dark) < 0.3 < 0.7 < min(light)


def test_a_window_that_opens_full_still_does(form: Any) -> None:
    full = importlib.import_module("System.Windows.Forms").FormWindowState.Maximized
    assert form.Handle
    form.WindowState = full
    TopBar(form, "night")
    assert form.WindowState == full
