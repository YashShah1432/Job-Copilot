"""One piece of work at a time, in its own thread, talking to the user through the dashboard."""

import logging
import re
import threading
import time
from collections.abc import Callable, Sequence
from typing import Any, Literal

from job_copilot.console import use_console
from job_copilot.core.background import UNUSED_SECONDS, seconds_unused, stay_awake
from job_copilot.core.paths import get_user_data_dir
from job_copilot.core.phone_messages import OPEN_QUESTION, Kind, PhoneMessage
from job_copilot.core.run_lock import RunLock
from job_copilot.packaged import LOG_NAME, is_packaged

type RunState = Literal["IDLE", "RUNNING", "WAITING"]

MAX_LINES = 2000
# A question goes to the phone once nobody seems to see it on the laptop.
UNANSWERED_SECONDS = 5
_WATCHING_SECONDS = 5  # an open page on the phone asks for news every second
_TITLES = {
    Kind.QUESTION: "JobCopilot has a question",
    Kind.APPLICATION: "Ready for you to check",
    Kind.LOGIN: "A site needs you",
}
_LOG = logging.getLogger(__name__)
# The same messages are used in the terminal, where the user types commands instead.
_BUTTONS = [
    (r"^PROCEED$", "This job suits you."),
    (r"^SKIP: [A-Z_]+\n", "This job does not suit you. "),
    (r"^PAUSED_LOGIN$", "The site asks you to log in."),
    (r"^PAUSED_BLOCKED$", "The site is limiting visits."),
    (r"^PAUSED_UNKNOWN_FIELD$", "Some answers are needed from you."),
    (
        r"^Your answers are needed in the browser window\.$",
        "Some answers are needed from you. Type them here or in the browser window.",
    ),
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

    def __init__(self, tell: Callable[[PhoneMessage], None] = lambda _: None) -> None:
        self.tell = tell  # notifies the phones
        self._asked_at: float | None = None  # until the phones know of the open question
        self._phone_seen_at = -float(_WATCHING_SECONDS)
        self._lock = threading.RLock()
        self._thread: threading.Thread | None = None
        self._stopping = False
        self._lines: list[str] = []
        self._first = 0  # number of the oldest line kept
        self._question: dict[str, Any] | None = None
        self._questions = 0
        self._answer: str | None = None
        self._typed: dict[int, str] | None = None  # for the fields of the open question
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

    def ask(self, question: str, choices: Sequence[str], kind: Kind, job: str) -> None:
        self.check()
        with self._lock:
            self._questions += 1
            self._answer = self._typed = None
            text = _for_dashboard(question).strip()
            self._question = {
                "id": self._questions,
                "text": text,
                "choices": list(choices),
                "kind": kind,
                "job": job,
                "fields": [],  # of a form, which can be answered here
                "round": 0,  # counts how often they changed
                "is_entering": False,
            }
            self._asked_at = time.monotonic()

    def show_fields(self, fields: list[dict[str, Any]]) -> None:
        with self._lock:
            if self._question:
                count = self._question["round"] + 1
                news = {"fields": fields, "round": count, "is_entering": False}
                self._question = self._question | news

    def fill(self, question_id: int, answers: dict[int, str]) -> bool:
        """Have these typed into the form. Returns False if that question is no longer open."""
        with self._lock:
            question = self._question
            if question is None or question["id"] != question_id or question["is_entering"]:
                return False
            if not answers or max(answers) >= len(question["fields"]) or min(answers) < 0:
                return False
            self._question = question | {"is_entering": True, "round": question["round"] + 1}
            self._typed = answers
            return True

    def typed(self) -> dict[int, str] | None:
        with self._lock:
            typed, self._typed = self._typed, None
            return typed

    def reply(self) -> str | None:
        self.check()
        self._tell_if_unseen()
        return self._answer

    def phone_is_open(self) -> None:
        """Somebody looks at JobCopilot on a phone right now."""
        self._phone_seen_at = time.monotonic()

    def _tell_if_unseen(self) -> None:
        """Once per question, and only if nobody is at the laptop or has it open on a phone."""
        with self._lock:
            question, now = self._question, time.monotonic()
            if question is None or self._asked_at is None:
                return
            if now - self._asked_at < UNANSWERED_SECONDS or seconds_unused() < UNUSED_SECONDS:
                return
            if now - self._phone_seen_at < _WATCHING_SECONDS:
                return
            self._asked_at = None
        title = _TITLES[question["kind"]]
        if question["job"]:
            title = f"{title}: {question['job']}"
        text = question["text"]
        if names := [f["question"] for f in question["fields"] if f["required"]]:
            text = f"Still to answer: {', '.join(names)}"
        self.tell(PhoneMessage(question["kind"], title, text, tag=OPEN_QUESTION))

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
