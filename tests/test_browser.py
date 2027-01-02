"""Getting the browser that JobCopilot works in. Nothing is downloaded here."""

import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from job_copilot.automation import browser
from job_copilot.automation.browser import BrowserError
from job_copilot.console import use_console


class Listener:
    def __init__(self, stop: bool = False) -> None:
        self.lines: list[str] = []
        self.stop = stop

    def say(self, text: str) -> None:
        self.lines.append(text)

    def ask(self, *_: object) -> None: ...

    def tell(self, message: object) -> None: ...

    def show_fields(self, fields: object) -> None: ...

    def typed(self) -> dict[int, str] | None:
        return None

    def reply(self) -> str | None:
        return None

    def withdraw(self) -> None: ...

    def check(self) -> None:
        if self.stop:
            raise KeyboardInterrupt


@pytest.fixture
def download(monkeypatch: pytest.MonkeyPatch) -> Callable[[int | None], list[Any]]:
    """Pretend to download. It ends with this exit code, or never ends by itself."""

    def pretend(code: int | None) -> list[Any]:
        events: list[Any] = []

        class Process:
            returncode = code

            def __init__(self, command: list[str], **_: object) -> None:
                events.append(command)

            def poll(self) -> int | None:
                return code

            def kill(self) -> None:
                events.append("ended")

        monkeypatch.setattr(subprocess, "Popen", Process)
        return events

    return pretend


def test_a_missing_browser_is_downloaded(download: Callable[[int | None], list[Any]]) -> None:
    events, listener = download(0), Listener()
    with use_console(listener):
        browser._download_chromium()
    assert events[0][-3:] == ["install", "--no-shell", "chromium"]
    assert Path(events[0][0]).name.startswith("node")
    assert "needed once" in listener.lines[0]
    assert listener.lines[-1] == "The browser is ready."


def test_a_failed_download_is_explained(download: Callable[[int | None], list[Any]]) -> None:
    download(1)
    with use_console(Listener()), pytest.raises(BrowserError, match="internet connection"):
        browser._download_chromium()


def test_the_user_can_stop_the_download(download: Callable[[int | None], list[Any]]) -> None:
    events = download(None)
    with use_console(Listener(stop=True)), pytest.raises(KeyboardInterrupt):
        browser._download_chromium()
    assert events[-1] == "ended"


def test_a_download_that_was_broken_off_does_not_count(tmp_path: Path) -> None:
    chromium = tmp_path / "chromium-1" / "chrome-win64" / "chrome.exe"
    assert not browser._is_installed(chromium)
    chromium.parent.mkdir(parents=True)
    chromium.touch()
    assert not browser._is_installed(chromium)
    (tmp_path / "chromium-1" / "INSTALLATION_COMPLETE").touch()
    assert browser._is_installed(chromium)
