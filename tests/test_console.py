"""When a question also shows a message in the corner of the screen."""

import threading
from collections.abc import Callable, Sequence

import pytest
from playwright.sync_api import Page

from job_copilot import console
from job_copilot.console import ask_user, use_console
from job_copilot.core.phone_messages import Kind, PhoneMessage


class Waiting:
    """The user answers after some looks."""

    def __init__(self, looks: int) -> None:
        self.looks = looks

    def say(self, text: str) -> None: ...

    def ask(self, question: str, choices: Sequence[str], kind: Kind, job: str) -> None:
        self.left = self.looks

    def reply(self) -> str | None:
        self.left -= 1
        return "yes" if self.left < 0 else None

    def withdraw(self) -> None: ...
    def check(self) -> None: ...
    def tell(self, message: PhoneMessage) -> None: ...
    def show_fields(self, fields: object) -> None: ...

    def typed(self) -> dict[int, str] | None:
        return None


@pytest.fixture
def messages(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    shown: list[tuple[str, str]] = []
    monkeypatch.setattr(console, "notify", lambda title, text: shown.append((title, text)))
    monkeypatch.setattr(console, "POLL_SECONDS", 0.01)
    return shown


def ended() -> None:
    for thread in threading.enumerate():
        if thread.name == "notify":
            thread.join(2)


def test_only_urgent_questions_call_a_user_who_is_there(messages: list[tuple[str, str]]) -> None:
    with use_console(Waiting(3)):
        assert ask_user(None, "Apply?", ("yes", "no")) == "yes"
        ended()
        assert messages == []
        assert ask_user(None, "\nThe site is\n  checking.", urgent=True) == "yes"
        ended()
        assert messages == [("JobCopilot needs you", "The site is checking.")]


def test_a_user_who_turned_away_is_called_once(
    messages: list[tuple[str, str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    with use_console(Waiting(3)):
        monkeypatch.setattr(console, "AWAY_SECONDS", -1)
        ask_user(None, "Check the form. " * 50)
        ended()
        assert len(messages) == 1
        assert len(messages[0][1]) == console.MAX_MESSAGE


def test_nobody_is_called_if_the_question_answers_itself(
    messages: list[tuple[str, str]],
) -> None:
    with use_console(Waiting(0)):  # as at night, when nobody is there
        ask_user(None, "Robots?", urgent=True)
    with use_console(Waiting(3)):
        assert ask_user(None, "Robots?", (), lambda: "done", urgent=True) == "done"
    ended()
    assert messages == []


def test_the_page_that_needs_the_user_comes_to_the_front(
    messages: list[tuple[str, str]],
    site: Callable[..., Page],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    page = site({"https://jobs.example.com/": "<p>Check</p>"})
    fronted: list[str] = []
    monkeypatch.setattr(Page, "bring_to_front", lambda tab: fronted.append(tab.url))
    with use_console(Waiting(2)):
        assert ask_user(page, "Robots?", urgent=True) == "yes"
    assert fronted == ["https://jobs.example.com/"]
