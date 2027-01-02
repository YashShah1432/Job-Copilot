"""What JobCopilot tells the user's phones by notification, and the sending of it."""

import json
import logging
import queue
import threading
import time
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

import httpx2

from job_copilot.core.phones import Phone, PhoneBook
from job_copilot.core.text import shortened
from job_copilot.core.web_push import MAX_BYTES, PushError, PushGoneError, PushKey, send_push

_LOG = logging.getLogger(__name__)
_TIMEOUT_SECONDS = 20
_PAUSES = (0, 5, 30)  # seconds before each try, as a laptop can be without internet for a moment
MAX_TITLE, MAX_TEXT = 80, 220


class Kind(StrEnum):
    """What a notification is about. The user can switch each one off for a phone."""

    QUESTION = "question"
    APPLICATION = "application"
    LOGIN = "login"
    JOBS = "jobs"
    INTERVIEW = "interview"
    REPLY = "reply"
    LIMIT = "limit"


LABELS = {
    Kind.QUESTION: "JobCopilot has a question or needs an answer for a form",
    Kind.APPLICATION: "An application is ready to check, or was sent",
    Kind.LOGIN: "A site needs you to log in, or checks for robots",
    Kind.JOBS: "New jobs that suit you were found",
    Kind.INTERVIEW: "A company invites you to an interview or a test, or makes an offer",
    Kind.REPLY: "A company answered something else",
    Kind.LIMIT: "The AI limit for today is reached",
}
# Somebody has to do something, so Android shows these at once, even if the phone is asleep.
_URGENT = (Kind.QUESTION, Kind.LOGIN, Kind.INTERVIEW)
# At most one question is open at a time, so a new one takes the place of the one before.
OPEN_QUESTION = "question"


@dataclass(frozen=True)
class PhoneMessage:
    kind: Kind
    title: str
    text: str
    page: str = "today"  # which page of the dashboard opens on a tap
    # A later one with the same tag takes its place. Empty: it stays beside the others.
    tag: str = ""

    def data(self) -> bytes:
        about = {
            "kind": self.kind,
            "title": shortened(self.title, MAX_TITLE),
            "text": shortened(self.text, MAX_TEXT),
            "page": self.page,
            "tag": self.tag,
        }
        data = json.dumps(about, ensure_ascii=False).encode()
        if len(data) > MAX_BYTES:
            raise ValueError("Too long for a notification")
        return data


TEST = PhoneMessage(
    Kind.QUESTION, "Notifications work", "JobCopilot reaches this phone.", "phone", "test"
)


def send_to(data_dir: Path, phone: Phone, message: PhoneMessage) -> None:
    """Send to one phone now, whatever it wants to hear about. Raises PushError."""
    if phone.push is None:
        raise PushError("Notifications are off on this phone.")
    try:
        with httpx2.Client(timeout=_TIMEOUT_SECONDS) as http:
            send_push(
                http,
                PushKey.of(data_dir),
                phone.push,
                message.data(),
                urgency="high" if message.kind in _URGENT else "normal",
                topic=message.tag,
            )
    except httpx2.HTTPError as error:
        raise PushError("The laptop could not reach the notification service.") from error


def wanting(phones: Sequence[Phone], kind: Kind) -> list[Phone]:
    return [phone for phone in phones if phone.push and kind not in phone.quiet_about]


def send_to_all(data_dir: Path, message: PhoneMessage, book: PhoneBook) -> list[str]:
    """Send to every phone that wants to hear of this. Returns the phones that are gone.

    A notification that gets lost is no reason to fail, so nothing is raised.
    """
    gone = []
    for phone in wanting(book.all(), message.kind):
        for pause in _PAUSES:
            time.sleep(pause)
            try:
                send_to(data_dir, phone, message)
                break
            except PushGoneError:
                gone.append(phone.id)
                break
            except PushError as error:
                _LOG.warning("A notification for a phone was not sent: %s", error)
    return gone


class Messenger:
    """Sends in its own thread, so that no work waits for it."""

    def __init__(self, data_dir: Path, book: PhoneBook) -> None:
        self._data_dir = data_dir
        self._book = book
        self._queue: queue.SimpleQueue[PhoneMessage] = queue.SimpleQueue()
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None

    def send(self, message: PhoneMessage) -> None:
        if not wanting(self._book.all(), message.kind):
            return
        self._queue.put(message)
        with self._lock:
            if self._thread is None:
                self._thread = threading.Thread(target=self._work, name="messenger", daemon=True)
                self._thread.start()

    def _work(self) -> None:
        while True:
            message = self._queue.get()
            try:
                for phone_id in send_to_all(self._data_dir, message, self._book):
                    self._book.set_push(phone_id, None)
            except Exception:  # the next one has to get through
                _LOG.exception("A notification was not sent")
