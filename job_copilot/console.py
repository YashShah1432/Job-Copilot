"""Where messages and questions go: the terminal, or the dashboard that started the run."""

import contextlib
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from contextvars import ContextVar
from typing import Protocol

from playwright.sync_api import Page

from job_copilot.automation.browser import current_page

YES_NO = ("yes", "no")
POLL_SECONDS = 0.2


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
_TERMINAL = Terminal()


def console() -> Console:
    return _console.get(_TERMINAL)


@contextlib.contextmanager
def use_console(chosen: Console) -> Iterator[None]:
    """Send everything said and asked in this thread to `chosen`."""
    token = _console.set(chosen)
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
) -> str:
    """Ask while keeping the browser responsive. `page` is None if it is closed.

    `notice` looks at the page again and again. Once it returns an answer, nobody has to give one.
    """
    console().ask(question, choices)
    while (reply := console().reply()) is None:
        if notice and (noticed := notice()) is not None:
            console().withdraw()
            return noticed
        if page is None:
            time.sleep(POLL_SECONDS)
        else:
            # Ends the wait with an error if the user closes the window.
            current_page(page.context).wait_for_timeout(POLL_SECONDS * 1000)
    return reply
