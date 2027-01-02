"""Where messages and questions go: the terminal, or the dashboard that started the run."""

import contextlib
import threading
import time
from collections import deque
from collections.abc import Callable, Iterator, Sequence
from contextvars import ContextVar
from typing import Any, Protocol

from playwright.sync_api import Error, Page

from job_copilot.automation.browser import current_page
from job_copilot.automation.open_fields import OpenFields
from job_copilot.core.background import UNUSED_SECONDS, seconds_unused
from job_copilot.core.notification import notify
from job_copilot.core.phone_messages import Kind, PhoneMessage

YES_NO = ("yes", "no")
ANSWERED = "answered"  # the reply once all that was open in a form is answered
POLL_SECONDS = 0.2
# After this long without a question, the user has probably turned to something else.
AWAY_SECONDS = 20
MAX_MESSAGE = 160


class Console(Protocol):
    def say(self, text: str) -> None: ...

    def ask(self, question: str, choices: Sequence[str], kind: Kind, job: str) -> None:
        """Show a question. Without choices, the user only confirms that they are done.

        `kind` and `job` say what it is about, for somebody who does not see the browser.
        """

    def reply(self) -> str | None:
        """The answer, or None while the user has not given one."""

    def withdraw(self) -> None:
        """The open question has answered itself."""

    def check(self) -> None:
        """Raises if the user asked to stop."""

    def show_fields(self, fields: list[dict[str, Any]]) -> None:
        """Questions of a form that can be answered here, as part of the open question."""

    def typed(self) -> dict[int, str] | None:
        """What the user typed for some of them, once."""

    def tell(self, message: PhoneMessage) -> None:
        """Something worth knowing on the phone, which needs no answer."""


class Terminal:
    def __init__(self) -> None:
        self._reader: threading.Thread | None = None
        self._reply = ""

    def say(self, text: str) -> None:
        print(text)

    def ask(self, question: str, choices: Sequence[str], kind: Kind, job: str) -> None:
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

    def show_fields(self, fields: list[dict[str, Any]]) -> None: ...  # the browser is beside it

    def typed(self) -> dict[int, str] | None:
        return None

    def tell(self, message: PhoneMessage) -> None: ...  # whoever reads the terminal is there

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


def tell_phone(
    kind: Kind,
    title: str,
    text: str,
    page: str = "today",
    *,
    tag: str = "",
    if_unused: bool = False,
) -> None:
    """Notify the user's phones, if JobCopilot runs in the dashboard or by itself.

    With `if_unused`, only if nobody is at the laptop, where it shows as well.
    """
    if not (if_unused and seconds_unused() < UNUSED_SECONDS):
        console().tell(PhoneMessage(kind, title, text, page, tag))


def ask_user(
    page: Page | None,
    question: str,
    choices: Sequence[str] = (),
    notice: Callable[[], str | None] | None = None,
    *,
    urgent: bool = False,
    kind: Kind = Kind.QUESTION,
    job: str = "",
    fields: OpenFields | None = None,
) -> str:
    """Ask while keeping the browser responsive. `page` is None if it is closed.

    `notice` looks at the page again and again. Once it returns an answer, nobody has to give one.
    If the user seems to be away, or it is `urgent`, Windows shows them a message too.
    `fields` are what a form still asks. They can be answered in the dashboard as well.
    """
    must_call = urgent or time.monotonic() - _last_answer[-1] > AWAY_SECONDS
    console().ask(question, choices, kind, job)
    if fields:
        console().show_fields(fields.shown())
    try:
        while (reply := console().reply()) is None:
            if notice and (noticed := notice()) is not None:
                console().withdraw()
                return noticed
            if fields and (typed := console().typed()) is not None:
                if fields.enter(typed):
                    console().withdraw()
                    return ANSWERED
                console().show_fields(fields.shown())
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
