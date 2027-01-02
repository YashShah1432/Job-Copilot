"""JobCopilot without its window: near the clock, with Windows, and with the laptop awake."""

import sys
import threading
from collections.abc import Callable
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any, cast

import pytest
from fastapi.testclient import TestClient

from job_copilot import main
from job_copilot.core import background
from job_copilot.core.background import Background, Waker, load_background, save_background
from job_copilot.ui import server
from job_copilot.ui.runs import Runner
from job_copilot.ui.server import create_app
from job_copilot.ui.window import Window
from tests.test_window import Event, FakeLibrary

SITE = "http://127.0.0.1"


@pytest.fixture
def client() -> TestClient:
    client = TestClient(create_app("launch"), base_url=SITE, headers={"Origin": SITE})
    client.get("/", params={"token": "launch"})
    return client


class Form:
    """The window of Windows Forms, as far as closing it goes."""

    def __init__(self) -> None:
        self.FormClosing = Event()
        self.FormClosed = Event()
        self.hidden = False

    def Hide(self) -> None:
        self.hidden = True

    def press_cross(self, reason: str = "UserClosing") -> bool:
        """Returns whether it stays."""
        event = SimpleNamespace(CloseReason=reason, Cancel=False)
        for handler in self.FormClosing.handlers:
            cast(Callable[[object, object], None], handler)(self, event)
        return bool(event.Cancel)


class FakeTray:
    made: list["FakeTray"] = []

    def __init__(self, form: object, show: Callable[[], None], end: Callable[[], None]) -> None:
        self.show, self.end, self.is_there = show, end, True
        FakeTray.made.append(self)

    def remove(self) -> None:
        self.is_there = False


@pytest.fixture
def opened(monkeypatch: pytest.MonkeyPatch) -> Callable[..., tuple[FakeLibrary, Form]]:
    monkeypatch.setattr("job_copilot.ui.window.Tray", FakeTray)
    monkeypatch.setattr("job_copilot.ui.window.TopBar", lambda *_: None)
    FakeTray.made = []

    def open_window(**options: Any) -> tuple[FakeLibrary, Form]:
        library, form = FakeLibrary(), Form()
        Window(cast(ModuleType, library), "http://127.0.0.1/", **options)
        library.window.native = form
        library.window.events.before_show.fire()
        library.window.native = None
        return library, form

    return open_window


def test_closing_the_window_only_hides_it(
    opened: Callable[..., tuple[FakeLibrary, Form]],
) -> None:
    told: list[bool] = []
    library, form = opened(stays=lambda: True, on_hidden=lambda: told.append(True))
    assert form.press_cross()
    assert form.hidden
    assert told == [True]
    FakeTray.made[0].show()
    assert library.log == ["shown"]
    FakeTray.made[0].show()  # it is there already
    assert library.log == ["shown"]
    FakeTray.made[0].end()
    assert library.closed.is_set()
    assert not form.press_cross()  # which ending the program does as well


def test_windows_can_still_shut_down(opened: Callable[..., tuple[FakeLibrary, Form]]) -> None:
    _, form = opened(stays=lambda: True)
    assert not form.press_cross("WindowsShutDown")
    form.FormClosed.fire()
    assert not FakeTray.made[0].is_there


def test_closing_ends_it_if_the_user_wants_that(
    opened: Callable[..., tuple[FakeLibrary, Form]],
) -> None:
    _, form = opened(stays=lambda: False)
    assert not form.press_cross()


def test_without_an_icon_the_window_never_hides(
    opened: Callable[..., tuple[FakeLibrary, Form]], monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(*_: object) -> None:
        raise RuntimeError("no such part")

    monkeypatch.setattr("job_copilot.ui.window.Tray", fail)
    _, form = opened(stays=lambda: True)
    assert not form.press_cross()


def test_windows_starts_it_without_a_window(
    opened: Callable[..., tuple[FakeLibrary, Form]], monkeypatch: pytest.MonkeyPatch
) -> None:
    library, _ = opened(hidden=True)
    assert library.options["hidden"] is True
    FakeTray.made[0].show()
    assert library.log == ["hidden", "shown"]

    asked: list[bool] = []

    def serve(*, in_background: bool) -> int:
        asked.append(in_background)
        return 0

    monkeypatch.setattr(main, "serve", serve)
    assert main.launch_app(["--background"]) == main.launch_app([]) == 0
    assert asked == [True, False]


def test_a_start_with_windows_leaves_a_running_copy_alone(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail() -> None:
        raise AssertionError("Nobody asked for the window")

    monkeypatch.setattr(server, "_is_taken", lambda: True)
    monkeypatch.setattr(server, "_is_running", lambda: True)
    monkeypatch.setattr(server, "_show_running", fail)
    assert server.serve(in_background=True) == 0


def test_the_user_is_told_once_where_it_went(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    told = threading.Semaphore(0)
    monkeypatch.setattr(server, "notify", lambda *_: told.release())
    server._tell_where_it_went()
    server._tell_where_it_went()
    assert told.acquire(timeout=5)
    assert not told.acquire(timeout=0.2)
    assert load_background(tmp_path).was_told


def test_a_damaged_file_does_not_keep_the_window_shut(tmp_path: Path) -> None:
    (tmp_path / background.FILE_NAME).write_text("{", encoding="utf-8")
    assert load_background(tmp_path) == Background()


def test_the_user_decides_what_goes_on(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    entries: list[str | None] = [None]
    monkeypatch.setattr(background, "_startup_entry", lambda: entries[-1])
    monkeypatch.setattr(background, "_write_startup_entry", entries.append)
    assert client.get("/api/background").json() == {
        "stays": True,
        "keeps_awake": False,
        "starts_with_windows": False,
    }
    wanted = {"stays": False, "keeps_awake": True, "starts_with_windows": True}
    assert client.put("/api/background", json=wanted).json() == wanted
    assert entries[-1] is not None and entries[-1].endswith("--background")
    assert entries[-1].startswith('"')  # a folder may have a space in its name
    assert load_background(tmp_path).keeps_awake
    wanted["starts_with_windows"] = False
    client.put("/api/background", json=wanted)
    client.put("/api/background", json=wanted)
    assert entries[1:] == [entries[1], None]


def test_ending_waits_for_the_work(client: TestClient) -> None:
    ended = threading.Event()
    client.app.state.end = ended.set  # type: ignore[attr-defined]
    runner: Runner = client.app.state.runner  # type: ignore[attr-defined]
    go_on = threading.Event()
    runner.start("search", lambda: int(not go_on.wait(10)))
    assert client.post("/api/end").status_code == 409
    go_on.set()
    runner.wait(5)
    assert client.post("/api/end").status_code == 200
    assert ended.wait(5)


def test_the_laptop_stays_awake_during_a_run(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[tuple[int, str]] = []

    def remember(state: int) -> None:
        seen.append((state, threading.current_thread().name))

    monkeypatch.setattr(background, "_set_state", remember)
    runner = Runner()
    runner.start("search", lambda: 0)
    runner.wait(5)
    # Windows forgets it with the thread, so the one of the run has to ask.
    assert [state for state, _ in seen] == [0x80000001]
    assert seen[0][1] != threading.current_thread().name


def test_the_laptop_stays_awake_only_while_it_is_plugged_in(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    states: list[int] = []
    changed = threading.Semaphore(0)

    def remember(state: int) -> None:
        states.append(state)
        changed.release()

    plugged_in = [True]
    monkeypatch.setattr(background, "_set_state", remember)
    monkeypatch.setattr(background, "is_plugged_in", lambda: plugged_in[0])
    waker = Waker(tmp_path)
    waker.start()
    save_background(tmp_path, Background(keeps_awake=True))
    waker.look_again()
    assert changed.acquire(timeout=5)
    plugged_in[0] = False
    waker.look_again()
    assert changed.acquire(timeout=5)
    waker.stop()
    assert states == [0x80000001, 0x80000000]


@pytest.mark.skipif(sys.platform != "win32", reason="Only Windows tells")
def test_windows_tells_about_the_power() -> None:
    assert background.is_plugged_in() in (True, False)
