"""The daily search: without a user, never twice at once, and only when it was turned on."""

import subprocess
import sys
from collections.abc import Callable
from datetime import datetime, time
from pathlib import Path
from typing import Any
from xml.etree import ElementTree

import pytest

from job_copilot import daily_commands, prepare_commands, search_commands
from job_copilot.console import ask_user, say
from job_copilot.core import notification, schedule
from job_copilot.core.jobs import JobPosting, JobStore
from job_copilot.core.run_lock import BusyError, RunLock
from job_copilot.core.schedule import ScheduleError, scheduled_time, unschedule
from job_copilot.daily_commands import last_result
from job_copilot.main import launch_app
from job_copilot.prepare_commands import open_desk
from job_copilot.ui.runs import Runner
from tests.world import World

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows only")


@pytest.fixture
def messages(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    shown: list[tuple[str, str]] = []
    monkeypatch.setattr(notification, "_show", lambda title, text: shown.append((title, text)))
    return shown


def searching(found: Callable[[JobStore], None], code: int = 0) -> Callable[[str], int]:
    def find_jobs(site: str) -> int:
        assert site == search_commands.ALL
        say("Searching")
        assert ask_user(None, "Is this a robot check?", ("continue", "stop")) == "stop"
        with open_desk() as desk:
            found(desk.store)
        return code

    return find_jobs


def add_job(store: JobStore) -> None:
    link = "https://jobs.lever.co/acme/0c1d2e3f-1111-2222-3333-444455556666"
    job = store.record(JobPosting(portal="lever", url=link, title="AI Engineer", company="Acme"))
    store.keep_description(job.job_id, "Python")


def test_new_jobs_are_found_prepared_and_announced(
    world: World, messages: list[tuple[str, str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(daily_commands, "find_jobs", searching(add_job))
    assert launch_app(["--daily"]) == 0
    assert messages == [
        ("1 new job for you", "1 job ready with a resume. Open JobCopilot to go on.")
    ]
    assert world.resumes() == 1
    result = last_result(world.data_dir)
    assert result is not None
    assert (result.new, result.prepared, result.has_problems) == (1, 1, False)
    assert result.lines[0] == "Searching"
    assert world.user.asked == []

    # The next day there is nothing new, so nobody is disturbed.
    monkeypatch.setattr(daily_commands, "find_jobs", searching(lambda _: None))
    monkeypatch.setattr(daily_commands, "utc_text", lambda: "2999-01-01T00:00:00+00:00")
    assert launch_app(["--daily"]) == 0
    assert len(messages) == 1


def test_a_site_that_needs_the_user_is_announced(
    world: World, messages: list[tuple[str, str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(daily_commands, "find_jobs", searching(lambda _: None, code=1))
    assert launch_app(["--daily"]) == 1
    [(title, text)] = messages
    assert title == "No new jobs today"
    assert "log in again" in text


def test_an_unexpected_error_is_kept_for_the_user(
    world: World, messages: list[tuple[str, str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    logged: list[str] = []
    monkeypatch.setattr(daily_commands._LOG, "exception", logged.append)
    monkeypatch.setattr(daily_commands, "find_jobs", lambda _: 1 // 0)
    assert launch_app(["--daily"]) == 1
    assert len(messages) == len(logged) == 1
    result = last_result(world.data_dir)
    assert result is not None
    assert "errors.log" in result.lines[-1]


def test_windows_starts_it_without_a_terminal(
    world: World, messages: list[tuple[str, str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    prepared: list[Path] = []
    monkeypatch.setattr("job_copilot.main.prepare", prepared.append)
    monkeypatch.setattr(daily_commands, "find_jobs", searching(add_job))
    monkeypatch.setattr(sys, "stdout", None)
    assert launch_app(["--daily"]) == 0
    assert prepared == [world.data_dir]


def test_a_failed_notification_changes_nothing(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*_: str) -> None:
        raise subprocess.CalledProcessError(1, "powershell")

    monkeypatch.setattr(notification, "_show", broken)
    monkeypatch.setattr(notification._LOG, "exception", lambda _: None)
    monkeypatch.setattr(daily_commands, "find_jobs", searching(add_job))
    assert launch_app(["--daily"]) == 0
    assert last_result(world.data_dir) is not None


def test_only_one_run_at_a_time(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(daily_commands, "WAIT_SECONDS", 0)
    with RunLock(tmp_path):
        with pytest.raises(BusyError):
            RunLock(tmp_path)
        assert launch_app(["--prepare"]) == 1
        assert launch_app(["--daily"]) == 1
        assert capsys.readouterr().out.count("already working") == 2
        runner = Runner()
        with pytest.raises(BusyError):
            runner.start("next", lambda: 0)
        assert not runner.is_busy()
    # Free again, also after a run that failed.
    monkeypatch.setattr("job_copilot.ui.runs._LOG.exception", lambda _: None)
    runner.start("next", lambda: 1 // 0)
    runner.wait(5)
    RunLock(tmp_path).release()


def test_the_daily_search_waits_for_other_work(
    world: World, messages: list[tuple[str, str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    other = RunLock(world.data_dir)
    monkeypatch.setattr("job_copilot.daily_commands.time.sleep", lambda _: other.release())
    monkeypatch.setattr(daily_commands, "find_jobs", searching(add_job))
    assert launch_app(["--daily"]) == 0
    assert len(messages) == 1


class Tasks:
    """Pretends to be schtasks.exe."""

    def __init__(self) -> None:
        self.xml: str | None = None
        self.refuses = False

    def __call__(self, *arguments: str) -> subprocess.CompletedProcess[str]:
        code, output = 0, ""
        if arguments[0] == "/Create":
            self.xml = Path(arguments[arguments.index("/XML") + 1]).read_text(encoding="utf-16")
            code = int(self.refuses)
        elif self.xml is None:
            code = 1
        elif arguments[0] == "/Query":
            output = self.xml
        else:
            self.xml = None
        assert schedule.TASK_NAME in arguments
        return subprocess.CompletedProcess(arguments, code, output, "ERROR: Access is denied.\n")


@pytest.fixture
def tasks(monkeypatch: pytest.MonkeyPatch) -> Tasks:
    tasks = Tasks()
    monkeypatch.setattr(schedule, "_schtasks", tasks)
    return tasks


def test_the_schedule_can_be_turned_on_and_off(tasks: Tasks) -> None:
    assert scheduled_time() is None
    schedule.schedule(time(8, 30))
    assert scheduled_time() == time(8, 30)
    assert tasks.xml is not None
    root = ElementTree.fromstring(tasks.xml.split("?>", 1)[1])  # noqa: S314 - our own text
    values: dict[str, Any] = {part.tag.rpartition("}")[2]: part.text for part in root.iter()}
    assert values["Arguments"].endswith("--daily")
    assert Path(values["Command"]).name in ("pythonw.exe", "python.exe")
    assert Path(values["Command"]).exists()
    assert (Path(values["WorkingDirectory"]) / "job_copilot").is_dir()
    assert values["RunLevel"] == "LeastPrivilege"
    unschedule()
    assert scheduled_time() is None
    unschedule()  # twice does no harm


def test_the_first_run_is_never_in_the_past() -> None:
    now = datetime(2026, 12, 31, 12, 0)
    assert schedule._next(time(12, 1), now) == datetime(2026, 12, 31, 12, 1)
    assert schedule._next(time(12, 0), now) == datetime(2027, 1, 1, 12, 0)


def test_the_program_schedules_itself(tasks: Tasks, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", r"C:\Tools & more\JobCopilot.exe")
    schedule.schedule(time(9))
    assert tasks.xml is not None
    assert r"<Command>C:\Tools &amp; more\JobCopilot.exe</Command>" in tasks.xml
    assert "<Arguments>--daily</Arguments>" in tasks.xml


def test_a_refusal_by_windows_is_shown(tasks: Tasks) -> None:
    tasks.refuses = True
    with pytest.raises(ScheduleError, match="Access is denied"):
        schedule.schedule(time(9))


def test_a_broken_task_counts_as_off(tasks: Tasks) -> None:
    tasks.xml = "<Task/>"
    assert scheduled_time() is None


def test_missing_ai_key_is_reported(
    world: World, messages: list[tuple[str, str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    from job_copilot.ai.groq_client import AiError

    def no_key(_: Path) -> None:
        raise AiError("Add your Groq key first.")

    monkeypatch.setattr(prepare_commands, "load_ai_settings", no_key)
    monkeypatch.setattr(daily_commands, "find_jobs", lambda _: 0)
    assert launch_app(["--daily"]) == 1
    result = last_result(world.data_dir)
    assert result is not None
    assert "Add your Groq key first." in result.lines
    assert len(messages) == 1
