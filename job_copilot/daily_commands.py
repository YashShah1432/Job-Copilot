"""`--daily`: look for new jobs and prepare them while nobody is there. Never applies."""

import json
import logging
import time
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path

from job_copilot.console import say, use_console
from job_copilot.core.database import utc_text
from job_copilot.core.notification import notify
from job_copilot.core.paths import get_user_data_dir
from job_copilot.core.run_lock import BusyError, RunLock
from job_copilot.core.text import plural
from job_copilot.packaged import LOG_NAME
from job_copilot.prepare_commands import KNOWN_ERRORS, open_desk, prepare_jobs
from job_copilot.search_commands import ALL, find_jobs

_LOG = logging.getLogger(__name__)
RESULT_NAME = "daily.json"
WAIT_SECONDS = 3600  # for work that is going on when the time comes
CHECK_SECONDS = 30
_MAX_LINES = 500


class Unattended:
    """A `Console` without a user: every question gets the answer that changes nothing."""

    def __init__(self) -> None:
        self.lines: list[str] = []
        self._reply = ""

    def say(self, text: str) -> None:
        self.lines += text.splitlines()
        del self.lines[:-_MAX_LINES]

    def ask(self, question: str, choices: Sequence[str]) -> None:
        self._reply = next((choice for choice in ("stop", "no") if choice in choices), "")
        self.say(f"{question}\n  Nobody was there to answer.")

    def reply(self) -> str | None:
        return self._reply

    def withdraw(self) -> None: ...

    def check(self) -> None: ...


@dataclass(frozen=True)
class DailyResult:
    ended_at: str
    new: int
    prepared: int
    has_problems: bool
    lines: list[str]

    @property
    def title(self) -> str:
        return f"{plural(self.new, 'new job')} for you" if self.new else "No new jobs today"

    @property
    def text(self) -> str:
        ready = f"{plural(self.prepared, 'job')} ready with a resume." if self.prepared else ""
        problem = (
            "Something needs you, for example a site where you must log in again."
            if self.has_problems
            else ""
        )
        return " ".join(filter(None, [ready, problem, "Open JobCopilot to go on."]))


def run_daily() -> int:
    data_dir = get_user_data_dir()
    deadline = time.monotonic() + WAIT_SECONDS
    while True:
        try:
            with RunLock(data_dir):
                result = _search_and_prepare(data_dir)
            break
        except BusyError as error:
            if time.monotonic() >= deadline:
                say(error)
                return 1
            time.sleep(CHECK_SECONDS)
    _save(data_dir, result)
    if result.new or result.has_problems:
        notify(result.title, result.text)
    return 1 if result.has_problems else 0


def _search_and_prepare(data_dir: Path) -> DailyResult:
    started = utc_text()
    listener = Unattended()
    new, prepared, has_problems = 0, 0, False
    with use_console(listener):
        try:
            has_problems = find_jobs(ALL) != 0
            has_problems = prepare_jobs() != 0 or has_problems
            with open_desk() as desk:
                jobs = {row["id"]: row for row in desk.waiting()}
                new = sum(row["created_at"] >= started for row in jobs.values())
                prepared = sum(
                    desk.is_checked(row) and desk.prepared_resume(job_id) is not None
                    for job_id, row in jobs.items()
                )
        except KNOWN_ERRORS as error:
            say(error)
            has_problems = True
        except Exception:  # nobody is there to see it, so it must be told later
            _LOG.exception("The daily search failed")
            say(f"Something went wrong. {data_dir / LOG_NAME} shows the details.")
            has_problems = True
    return DailyResult(utc_text(), new, prepared, has_problems, listener.lines)


def _save(data_dir: Path, result: DailyResult) -> None:
    path = data_dir / RESULT_NAME
    temporary = path.with_name(f"{path.name}.tmp")
    temporary.write_text(json.dumps(asdict(result), ensure_ascii=False), encoding="utf-8")
    temporary.replace(path)


def last_result(data_dir: Path) -> DailyResult | None:
    try:
        return DailyResult(**json.loads((data_dir / RESULT_NAME).read_text(encoding="utf-8")))
    except (OSError, TypeError, ValueError):
        return None
