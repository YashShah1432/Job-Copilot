"""JobCopilot's own window, with a stand-in for the library that shows it."""

import importlib
import socket
import sys
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any, cast

import httpx2
import pytest

from job_copilot.console import ask_user
from job_copilot.ui import server
from job_copilot.ui import window as window_module
from job_copilot.ui.window import Window


class Event:
    def __init__(self) -> None:
        self.handlers: list[Callable[[], object]] = []

    def __iadd__(self, handler: Callable[[], object]) -> "Event":
        self.handlers.append(handler)
        return self

    def fire(self) -> None:
        for handler in self.handlers:
            handler()


class FakeLibrary:
    """Acts like pywebview: `start` only returns once the window is closed."""

    def __init__(self, use: Callable[["FakeLibrary"], None] = lambda _: None) -> None:
        self.settings: dict[str, object] = {}
        self.use = use
        self.closed = threading.Event()
        self.log: list[str] = []
        self.address = ""
        self.options: dict[str, object] = {}
        self.window: Any = None

    def create_window(self, title: str, address: str, **options: object) -> Any:
        self.address = address
        self.options = options
        assert "confirm_close" not in options  # the window closes at once
        names = ("minimized", "restored", "maximized", "before_show")
        self.log += ["hidden"] if options["hidden"] else []
        self.window = SimpleNamespace(
            events=SimpleNamespace(**{name: Event() for name in names}),
            native=None,
            show=lambda: self.log.append("shown"),
            restore=lambda: self.log.append("restored"),
            maximize=lambda: self.log.append("maximized"),
            destroy=self.closed.set,
        )
        return self.window

    def start(self, **_: object) -> None:
        self.use(self)
        assert self.closed.wait(20)


@pytest.fixture
def port(monkeypatch: pytest.MonkeyPatch) -> int:
    with closing(socket.socket()) as probe:
        probe.bind(("127.0.0.1", 0))
        number: int = probe.getsockname()[1]
    monkeypatch.setattr(server, "PORT", number)
    return number


def serve(monkeypatch: pytest.MonkeyPatch, library: FakeLibrary) -> int:
    monkeypatch.setattr(server, "find_library", lambda: library)
    # In a thread of its own, because the browser tests keep an event loop in this one.
    with ThreadPoolExecutor() as pool:
        return pool.submit(server.serve).result(timeout=60)


def test_the_window_opens_the_dashboard_and_ends_the_program(
    port: int, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("JOB_COPILOT_DATA_DIR", str(tmp_path))
    pages: list[int] = []

    def use(library: FakeLibrary) -> None:
        with httpx2.Client(trust_env=False) as page:
            pages.append(page.get(library.address, follow_redirects=True).status_code)
            pages.append(page.get(f"http://127.0.0.1:{port}/static/app.js").status_code)
        # The address works once, so a copy of it is worth nothing.
        pages.append(httpx2.get(library.address, trust_env=False).status_code)
        library.closed.set()

    library = FakeLibrary(use)
    assert serve(monkeypatch, library) == 0
    assert pages == [200, 200, 401]
    assert library.options["maximized"] is True
    assert library.settings == {"ALLOW_DOWNLOADS": True, "ALLOW_FILE_URLS": False}
    with closing(socket.socket()) as probe:
        probe.bind(("127.0.0.1", port))  # the server has ended


def test_a_second_start_brings_the_window_to_the_front(
    port: int, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    results: list[int] = []

    def use(library: FakeLibrary) -> None:
        events = library.window.events
        events.minimized.fire()
        results.append(server.serve())  # it filled the screen before, so it does again
        events.maximized.fire()
        events.restored.fire()  # the user made it smaller
        events.minimized.fire()
        results.append(server.serve())
        results.append(
            httpx2.post(
                f"http://127.0.0.1:{port}/api/show",
                headers={"Origin": "https://evil.example.com"},
                trust_env=False,
            ).status_code
        )
        library.closed.set()

    library = FakeLibrary(use)
    assert serve(monkeypatch, library) == 0
    assert results == [0, 0, 403]
    assert library.log == ["maximized", "restored"]
    assert "already open" in capsys.readouterr().out


def test_closing_ends_the_work_without_a_question(
    port: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    ended: list[bool] = []
    answers: list[object] = []

    def work() -> int:
        try:
            ask_user(None, "Wait?")
        finally:
            # As when a browser is closed. Starting again now must wait, and not find a dead window.
            answers.append(server._show_running())
            ended.append(True)
        return 0

    apps: list[Any] = []
    create = server.create_app

    def keep(token: str) -> Any:
        apps.append(create(token))
        return apps[0]

    monkeypatch.setattr(server, "create_app", keep)

    def use(library: FakeLibrary) -> None:
        apps[0].state.runner.start("next", work)
        answers.append(server._show_running())
        library.closed.set()  # the user presses the cross

    library = FakeLibrary(use)
    assert serve(monkeypatch, library) == 0
    assert answers == ["shown", "closing"]
    assert ended == [True]


def test_a_start_while_the_last_one_ends_waits_for_it(
    port: int, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("JOB_COPILOT_DATA_DIR", str(tmp_path))
    old = socket.socket()
    old.bind(("127.0.0.1", port))
    monkeypatch.setattr(server, "_is_running", lambda: True)
    monkeypatch.setattr(server, "_show_running", lambda: "closing")
    threading.Timer(0.6, old.close).start()
    opened = FakeLibrary(lambda library: library.closed.set())
    assert serve(monkeypatch, opened) == 0
    assert opened.address  # its own window


def test_a_window_that_was_not_minimised_keeps_its_size() -> None:
    library = FakeLibrary()
    window = Window(library, "http://127.0.0.1/")  # type: ignore[arg-type]
    window.show()
    assert library.log == []
    window.close()
    assert library.closed.is_set()


@pytest.mark.skipif(sys.platform != "win32", reason="Only Windows has these windows")
def test_the_window_comes_to_the_front_from_another_thread() -> None:
    """With the own bar at the top, this froze the window for good."""
    importlib.import_module("clr")
    actions: list[Any] = []
    form = SimpleNamespace(TopMost=False, BeginInvoke=actions.append, Activate=lambda: None)
    window_module._bring_to_front(form)
    assert form.TopMost is False
    assert len(actions) == 1  # nothing was changed here


def test_restart_closes_the_window_and_starts_the_new_program(
    port: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(server, "_run_updated_program", lambda: 5)

    def use(library: FakeLibrary) -> None:
        address = f"http://127.0.0.1:{port}"
        with httpx2.Client(headers={"Origin": address}, trust_env=False) as page:
            page.get(library.address, follow_redirects=True)
            page.post(f"{address}/api/restart").raise_for_status()

    assert serve(monkeypatch, FakeLibrary(use)) == 5


def test_the_bar_follows_the_look_of_the_page(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[str] = []
    bar = SimpleNamespace(paint_soon=seen.append)

    def put(form: object, look: str) -> object:
        seen.append(f"{form} by {look}")
        return bar

    library = FakeLibrary()
    window = Window(cast(ModuleType, library), "http://127.0.0.1/", "day")
    window.paint("night")  # before there is a bar
    library.window.native = "form"
    monkeypatch.setattr("job_copilot.ui.window.TopBar", put)
    library.window.events.before_show.fire()
    window.paint("day")
    assert seen == ["form by night", "day"]


def test_without_an_own_bar_the_one_of_windows_stays(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def fail(*_: object) -> None:
        raise RuntimeError("no such part")

    library = FakeLibrary()
    window = Window(cast(ModuleType, library), "http://127.0.0.1/")
    library.window.native = None
    monkeypatch.setattr("job_copilot.ui.window.TopBar", fail)
    library.window.events.before_show.fire()
    window.paint("day")
    assert "keeps the bar of Windows" in caplog.text
