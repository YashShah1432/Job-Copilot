"""Where messages and questions go: the terminal, or the dashboard that started the run."""

import contextlib
import threading
import time
from collections import deque
from collections.abc import Callable, Iterator, Sequence
from contextvars import ContextVar
from typing import Protocol

from playwright.sync_api import Error, Page

from job_copilot.automation.browser import current_page
from job_copilot.core.notification import notify

YES_NO = ("yes", "no")
POLL_SECONDS = 0.2
# After this long without a question, the user has probably turned to something else.
AWAY_SECONDS = 20
MAX_MESSAGE = 160


class Console(Protocol):
    def say(self, text: str) -> None: ...

    def ask(self, question: str, choices: Sequence[str]) -> None:
        """Show a question. Without choices, the user only confirms that they are done."""

    def reply(self) -> str | None:
        """The answer, or None while the user has not given one."""

    def withdraw(self) -> None:
        """The open question has answered itself."""

    def check(self) -> None:
        """Raises if the user asked to stop."""


class Terminal:
    def __init__(self) -> None:
        self._reader: threading.Thread | None = None
        self._reply = ""

    def say(self, text: str) -> None:
        print(text)

    def ask(self, question: str, choices: Sequence[str]) -> None:
        if choices:
            *others, last = choices
            print(f"{question}\n  Type {', '.join(others)} or {last}: ", end="", flush=True)
        else:
            print(f"{question}\n  Then press Enter here. ", end="", flush=True)
        # After a closed window the last reader still waits, and would take the next answer.
        if self._reader is None or not self._reader.is_alive():
            self._reader = threading.Thread(target=self._read, daemon=True)
            self._reader.start()

    def reply(self) -> str | None:
        return None if self._reader and self._reader.is_alive() else self._reply

    def withdraw(self) -> None:
        print()  # the reader goes on waiting, for the answer to the next question

    def check(self) -> None: ...

    def _read(self) -> None:
        self._reply = ""
        with contextlib.suppress(EOFError):
            self._reply = input().strip()


_console: ContextVar[Console] = ContextVar("console")
# When the user last dealt with something.
_last_answer = deque([time.monotonic()], maxlen=1)
_TERMINAL = Terminal()


def console() -> Console:
    return _console.get(_TERMINAL)


@contextlib.contextmanager
def use_console(chosen: Console) -> Iterator[None]:
    """Send everything said and asked in this thread to `chosen`."""
    token = _console.set(chosen)
    _last_answer.append(time.monotonic())
    try:
        yield
    finally:
        _console.reset(token)


def say(text: object) -> None:
    console().say(str(text))


def ask_user(
    page: Page | None,
    question: str,
    choices: Sequence[str] = (),
    notice: Callable[[], str | None] | None = None,
    *,
    urgent: bool = False,
) -> str:
    """Ask while keeping the browser responsive. `page` is None if it is closed.

    `notice` looks at the page again and again. Once it returns an answer, nobody has to give one.
    If the user seems to be away, or it is `urgent`, Windows shows them a message too.
    """
    must_call = urgent or time.monotonic() - _last_answer[-1] > AWAY_SECONDS
    console().ask(question, choices)
    try:
        while (reply := console().reply()) is None:
            if notice and (noticed := notice()) is not None:
                console().withdraw()
                return noticed
            if must_call:  # not if there was an answer at once, as at night
                must_call = False
                call_user(page, question)
            if page is None:
                time.sleep(POLL_SECONDS)
            else:
                # Ends the wait with an error if the user closes the window.
                current_page(page.context).wait_for_timeout(POLL_SECONDS * 1000)
        return reply
    finally:
        _last_answer.append(time.monotonic())


def call_user(page: Page | None, question: str) -> None:
    """Show a Windows message, and the browser window in front."""
    if page:
        with contextlib.suppress(Error):
            current_page(page.context).bring_to_front()
    text = " ".join(question.split())[:MAX_MESSAGE]
    # It takes a second or two, and the browser has to stay responsive.
    message = ("JobCopilot needs you", text)
    threading.Thread(target=notify, args=message, name="notify", daemon=True).start()
