"""JobCopilot as a Windows program: no terminal, and a browser outside the program."""

import logging
import os
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

from job_copilot import main, packaged
from job_copilot.console import say
from job_copilot.ui import runs, server
from job_copilot.ui.runs import Runner


@pytest.fixture
def program(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """Looks like the packaged program, with this data folder."""
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)
    monkeypatch.setenv("JOB_COPILOT_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", "")
    monkeypatch.delenv("PLAYWRIGHT_BROWSERS_PATH")
    root = logging.getLogger()
    before = root.handlers[:]
    yield tmp_path
    for handler in set(root.handlers) - set(before):
        handler.close()
        root.removeHandler(handler)


def test_it_starts_without_a_terminal(program: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(main, "serve", lambda *, in_background: say("Hello"))
    main.launch_app([])
    assert (program / "job_copilot.db").exists()
    assert os.environ["PLAYWRIGHT_BROWSERS_PATH"] == str(program / "local" / "ms-playwright")


def test_problems_are_kept_in_a_file_without_tokens(program: Path) -> None:
    packaged.prepare(program)

    def work() -> int:
        raise RuntimeError('Timeout at "https://jobs.example.com/login?token=secret#code=hidden"')

    runner = Runner()
    runner.start("next", work)
    runner.wait(5)
    [line] = runner.snapshot()["lines"]
    assert str(program / packaged.LOG_NAME) in line
    log = (program / packaged.LOG_NAME).read_text(encoding="utf-8")
    assert "RuntimeError" in log
    assert 'https://jobs.example.com/login?..."' in log
    assert "secret" not in log
    assert "hidden" not in log


@pytest.mark.parametrize("taken", [True, False])
def test_problems_at_the_start_are_shown(
    program: Path, monkeypatch: pytest.MonkeyPatch, taken: bool
) -> None:
    packaged.prepare(program)
    shown: list[str] = []
    monkeypatch.setattr(server, "show_message", shown.append)
    monkeypatch.setattr(server, "_is_taken", lambda: taken)
    monkeypatch.setattr(server, "_is_running", lambda: False)
    assert server.serve() == 1
    assert ("Another program" if taken else "WebView2") in shown[0]


def test_from_source_nothing_changes(monkeypatch: pytest.MonkeyPatch) -> None:
    assert not packaged.is_packaged()
    monkeypatch.setattr(runs._LOG, "exception", lambda _: None)
    runner = Runner()
    runner.start("next", lambda: 1 // 0)
    runner.wait(5)
    assert "terminal" in runner.snapshot()["lines"][0]
