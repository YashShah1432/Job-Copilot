"""What the phone is told, and when it is left in peace."""

import sqlite3
import time
from collections.abc import Callable, Iterator, Sequence
from decimal import Decimal
from pathlib import Path

import pytest
from playwright.sync_api import Page

from job_copilot import console, daily_commands, prepare_commands, reply_commands
from job_copilot.apply_commands import apply_to_job
from job_copilot.automation.assistant import Report, RunState
from job_copilot.browser_commands import show_report, tell_login_needed
from job_copilot.console import use_console
from job_copilot.core.application_email import GmailAccount
from job_copilot.core.budget import AiBudget, DailyBudgetReachedError
from job_copilot.core.database import DATABASE_NAME, open_database
from job_copilot.core.phone_messages import LABELS, OPEN_QUESTION, Kind, PhoneMessage
from job_copilot.daily_commands import Unattended
from job_copilot.ui import runs
from job_copilot.ui.runs import Runner
from tests.mail_server import MailServer
from tests.test_job_page import job_data
from tests.test_prepare import found
from tests.test_reply_commands import add_application, conn, raw_mail, server  # noqa: F401
from tests.world import World


class Phone(Unattended):
    """Keeps what the phone would be told."""

    def __init__(self) -> None:
        super().__init__()
        self.told: list[PhoneMessage] = []

    def tell(self, message: PhoneMessage) -> None:
        self.told.append(message)


@pytest.fixture
def listening() -> Iterator[Phone]:
    with use_console(phone := Phone()):
        yield phone


@pytest.fixture
def unused(monkeypatch: pytest.MonkeyPatch) -> Callable[[float], None]:
    """Say how long ago somebody used the laptop."""

    def unused(seconds: float) -> None:
        for module in (console, runs):
            monkeypatch.setattr(module, "seconds_unused", lambda: seconds)

    unused(3600)
    monkeypatch.setattr(runs, "UNANSWERED_SECONDS", 0)
    return unused


def test_every_kind_can_be_switched_off() -> None:
    assert LABELS.keys() == set(Kind)


def test_an_open_question_goes_to_the_phone_once(unused: Callable[[float], None]) -> None:
    told: list[PhoneMessage] = []
    runner = Runner(told.append)
    runner.ask("\nDid you submit it?", ("yes", "no"), Kind.APPLICATION, "Data Analyst, Acme")
    for _ in range(3):
        assert runner.reply() is None
    text = "Did you submit it?"
    title = "Ready for you to check: Data Analyst, Acme"
    assert told == [PhoneMessage(Kind.APPLICATION, title, text, "today", OPEN_QUESTION)]
    runner.ask("Another one?", (), Kind.QUESTION, "")
    runner.reply()
    assert told[1].title == "JobCopilot has a question"


def test_nobody_is_disturbed_who_sees_the_question_anyway(
    unused: Callable[[float], None], monkeypatch: pytest.MonkeyPatch
) -> None:
    told: list[PhoneMessage] = []
    runner = Runner(told.append)
    unused(10)
    runner.ask("Apply?", ("yes", "no"), Kind.QUESTION, "")
    runner.reply()
    assert told == []  # somebody is at the laptop
    unused(61)
    runner.phone_is_open()
    runner.reply()
    assert told == []  # the phone shows it already
    now = time.monotonic()
    monkeypatch.setattr(time, "monotonic", lambda: now + 6)
    runner.reply()
    assert len(told) == 1  # and put away again, while the question is still open
    runner.ask("Robots?", (), Kind.LOGIN, "")
    runner.withdraw()
    runner.reply()
    assert len(told) == 1


@pytest.mark.parametrize(
    "state, kind",
    [
        (RunState.PAUSED_LOGIN, Kind.LOGIN),
        (RunState.PAUSED_BLOCKED, Kind.LOGIN),
        (RunState.PAUSED_REVIEW, Kind.APPLICATION),
        (RunState.PAUSED_UNKNOWN_FIELD, Kind.QUESTION),
    ],
)
def test_a_pause_says_what_it_is_about(
    world: World, site: Callable[..., Page], state: RunState, kind: Kind
) -> None:
    page = site({"https://jobs.example.com/": "<p>Hello</p>"})
    show_report(page, Report(state, company="Acme"))
    assert world.user.about == [(kind, "Acme")]


def test_new_suitable_jobs_are_told_with_the_best_one(world: World, listening: Phone) -> None:
    found(world, "AI Engineer", "Junior AI Engineer")
    assert prepare_commands.check_jobs() == 0
    [message] = listening.told
    assert message.kind is Kind.JOBS
    assert message.title == "2 new jobs suit you"
    assert "% match) and 1 more" in message.text
    assert message.page == "jobs/waiting"
    assert prepare_commands.check_jobs() == 0  # they are no news any more
    assert len(listening.told) == 1


def test_a_sent_application_is_told(
    world: World, site: Callable[..., Page], listening: Phone
) -> None:
    link = "https://jobs.example.com/apply/7"
    thanks = "<h1>Thank you for applying!</h1>"
    site({link: job_data() + "<label>Email* <input></label><button>Submit</button>"})

    def submit(page: Page) -> None:
        page.evaluate("html => { document.body.innerHTML = html; }", thanks)

    world.user.replies = {"Did you submit": submit}
    apply_to_job(link)
    sent = [m for m in listening.told if m.title.startswith("Sent:")]
    assert [m.kind for m in sent] == [Kind.APPLICATION]
    assert (Kind.APPLICATION, sent[0].text.split(".")[0]) in [
        (kind, job.split(",")[0]) for kind, job in world.user.about
    ]


def test_answers_from_companies_are_told(
    world: World,
    conn: sqlite3.Connection,  # noqa: F811
    server: object,  # noqa: F811
    listening: Phone,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert isinstance(server, MailServer)
    for number, (company, text) in enumerate(
        [
            ("Acme", "We would like to invite you to an interview."),
            ("Globex", "Unfortunately we will not move forward with your application."),
            ("Initech", "We have received your application."),
        ],
        start=1,
    ):
        add_application(conn, company, number)
        server.mails.append(raw_mail(company, text, number))
    reply_commands.look_for_replies(conn, GmailAccount("asha@example.com", "secret"))
    assert sorted((m.kind, m.title) for m in listening.told) == [
        (Kind.INTERVIEW, "Acme Labs Pvt. Ltd.: interview"),
        (Kind.REPLY, "Globex: rejected"),
    ]


def test_the_ai_limit_is_told_once_in_a_run(db: sqlite3.Connection) -> None:
    told: list[str] = []
    budget = AiBudget(db, Decimal("0.0001"), on_reached=told.append)
    for _ in range(3):
        with pytest.raises(DailyBudgetReachedError):
            budget.reserve("openai/gpt-oss-20b", "x" * 9000, 9000)
    assert told == ["$0.00 of $0.00 is used. Jobs are checked again after midnight."]


def test_a_missing_login_is_told_only_if_nobody_is_at_the_laptop(
    unused: Callable[[float], None], listening: Phone
) -> None:
    tell_login_needed("linkedin")
    [message] = listening.told
    assert (message.title, message.page) == ("Log in to LinkedIn", "accounts")
    unused(5)
    tell_login_needed("linkedin")
    assert len(listening.told) == 1


def test_the_daily_search_tells_the_phone_too(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent: list[PhoneMessage] = []

    def send(data_dir: Path, message: PhoneMessage, _: object) -> Sequence[str]:
        assert data_dir == tmp_path
        sent.append(message)
        return []

    monkeypatch.setattr(daily_commands, "send_to_all", send)
    open_database(tmp_path / DATABASE_NAME).close()
    message = PhoneMessage(Kind.JOBS, "1 new job suits you", "Acme")
    Unattended().tell(message)
    assert sent == [message]
