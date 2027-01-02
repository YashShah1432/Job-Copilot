"""One piece of work at a time, in its own thread, talking to the user through the dashboard."""

import logging
import re
import threading
from collections.abc import Callable, Sequence
from typing import Any, Literal

from job_copilot.console import use_console
from job_copilot.core.background import stay_awake
from job_copilot.core.paths import get_user_data_dir
from job_copilot.core.run_lock import RunLock
from job_copilot.packaged import LOG_NAME, is_packaged

type RunState = Literal["IDLE", "RUNNING", "WAITING"]

MAX_LINES = 2000
_LOG = logging.getLogger(__name__)
# The same messages are used in the terminal, where the user types commands instead.
_BUTTONS = [
    (r"^PROCEED$", "This job suits you."),
    (r"^SKIP: [A-Z_]+\n", "This job does not suit you. "),
    (r"^PAUSED_LOGIN$", "The site asks you to log in."),
    (r"^PAUSED_BLOCKED$", "The site is limiting visits."),
    (r"^PAUSED_UNKNOWN_FIELD$", "Some answers are needed from you."),
    (r"^PAUSED_NEXT_STEP$", "This page is ready for the next step."),
    (r"^PAUSED_REVIEW$", "The form is ready for you to check."),
    (r"^Stopped: [A-Z_]+\. ", "Stopped. "),
    (r"Run: job-copilot --login (\S+)", r"Log in to \1 on the Accounts page."),
    (r"[Rr]un: job-copilot --gmail", "connect Gmail on the Accounts page."),
    (r": job-copilot --confirm-points", " on the Resume page."),
    (r"Run --next again, or --search for new jobs\.", "Start again, or look for new jobs."),
    (r"Run: job-copilot --search", "Press Find new jobs."),
    (r"Go through them with: job-copilot --next", "Press Start applying to go through them."),
    (r"To continue later: job-copilot --apply \S+", "It stays under Jobs, in To confirm."),
]


class AlreadyRunningError(Exception):
    pass


class StopRequestedError(Exception):
    """The user pressed Stop. Not a BrowserError, so that nothing treats it as a problem."""


class Runner:
    """Implements `Console` for the thread that does the work."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._thread: threading.Thread | None = None
        self._stopping = False
        self._lines: list[str] = []
        self._first = 0  # number of the oldest line kept
        self._question: dict[str, Any] | None = None
        self._questions = 0
        self._answer: str | None = None
        self._task = ""

    def start(self, task: str, work: Callable[[], int]) -> None:
        """Raises AlreadyRunningError, or BusyError if another JobCopilot is working."""
        with self._lock:
            if self.is_busy():
                raise AlreadyRunningError
            lock = RunLock(get_user_data_dir())  # freed when the thread ends
            self._first += len(self._lines)
            self._lines = []
            self._stopping, self._question, self._answer = False, None, None
            self._task = task
            self._thread = threading.Thread(target=self._work, args=(work, lock), daemon=True)
            self._thread.start()

    def stop(self) -> None:
        with self._lock:
            self._stopping = self.is_busy()

    def answer(self, question_id: int, answer: str) -> bool:
        """Returns False if that question is no longer open, or has no such choice."""
        with self._lock:
            if self._question is None or self._question["id"] != question_id:
                return False
            if answer not in (self._question["choices"] or [""]):
                return False
            self._question, self._answer = None, answer
            return True

    def snapshot(self, after: int = 0) -> dict[str, Any]:
        """The state, and the lines from number `after` on."""
        with self._lock:
            busy = self.is_busy()
            state: RunState = (
                "WAITING" if busy and self._question else "RUNNING" if busy else "IDLE"
            )
            return {
                "state": state,
                "task": self._task,
                "stopping": busy and self._stopping,
                "question": self._question if busy else None,
                "first": self._first,
                "next": self._first + len(self._lines),
                "lines": self._lines[max(0, after - self._first) :],
            }

    def say(self, text: str) -> None:
        self.check()
        self._add(text)

    def ask(self, question: str, choices: Sequence[str]) -> None:
        self.check()
        with self._lock:
            self._questions += 1
            self._answer = None
            text = _for_dashboard(question).strip()
            self._question = {"id": self._questions, "text": text, "choices": list(choices)}

    def reply(self) -> str | None:
        self.check()
        return self._answer

    def withdraw(self) -> None:
        with self._lock:
            self._question = None

    def check(self) -> None:
        if self._stopping:
            raise StopRequestedError

    def wait(self, seconds: float) -> None:
        """Until the work has ended, but not longer than this."""
        if self._thread:
            self._thread.join(seconds)

    def is_busy(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def _add(self, text: str) -> None:
        with self._lock:
            self._lines += _for_dashboard(text).splitlines()
            extra = max(0, len(self._lines) - MAX_LINES)
            self._lines = self._lines[extra:]
            self._first += extra

    def _work(self, work: Callable[[], int], lock: RunLock) -> None:
        stay_awake()  # until this thread ends
        try:
            with use_console(self):
                work()
        except StopRequestedError:
            self._add("Stopped. Nothing was submitted by JobCopilot.")
        except Exception:
            _LOG.exception("The run failed")
            place = str(get_user_data_dir() / LOG_NAME) if is_packaged() else "The terminal"
            self._add(f"Something went wrong, so the run ended. {place} shows the details.")
        finally:
            lock.release()


def _for_dashboard(text: str) -> str:
    for pattern, replacement in _BUTTONS:
        text = re.sub(pattern, replacement, text, flags=re.MULTILINE)
    return text
