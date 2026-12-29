"""Whole runs in which JobCopilot logs in by itself with the login the user saved."""

import imaplib
import sys
from collections.abc import Callable, Iterator
from contextlib import closing
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage

import pytest
from playwright.sync_api import Page

from job_copilot import browser_commands
from job_copilot.automation import sign_in
from job_copilot.core.database import DATABASE_NAME, open_database
from job_copilot.core.jobs import JobPosting, JobStatus, JobStore
from job_copilot.core.site_login import AccountState, SiteAccounts, SiteLogin, save_site_login
from job_copilot.main import launch_app
from tests.mail_server import MailServer
from tests.test_job_page import NAUKRI, UNSTOP, UNSTOP_DATA, job_data, unstop_data
from tests.test_sign_in import CODE, FORM, HOST, PASSWORD, PHONE, URL, workday
from tests.world import World

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="saved logins need Windows")
EMAIL = "asha@example.com"
QUESTIONS = FORM.replace("<form", "<main><form").replace(
    "</form>", "<label>Phone <input></label><label>City <input></label></form></main>"
)


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> Iterator[MailServer]:
    monkeypatch.setattr(sign_in, "ANSWER_WAIT_SECONDS", 2)
    monkeypatch.setattr(sign_in, "FORM_WAIT_SECONDS", 1)
    monkeypatch.setattr(sign_in, "MAIL_WAIT_SECONDS", 3)
    monkeypatch.setattr(sign_in, "MAIL_PAUSE_MS", 100)
    monkeypatch.setattr(sign_in, "LOOK_MS", 50)
    with MailServer() as server:
        monkeypatch.setattr(imaplib, "IMAP4_SSL", server.client())
        yield server
        server.shutdown()


def save(world: World, *, creates: bool = True) -> None:
    save_site_login(world.data_dir, SiteLogin(EMAIL, PASSWORD, creates_accounts=creates))


def code_mail() -> bytes:
    mail = EmailMessage()
    mail["From"], mail["Subject"] = "acme@myworkday.com", "Your code"
    mail["Date"] = "Tue, 29 Dec 2026 10:00:00 +0000"
    mail.set_content("Your verification code is 482913.")
    return mail.as_bytes()


def test_from_a_job_through_a_new_account_to_the_filled_form(
    world: World,
    site: Callable[..., Page],
    server: MailServer,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    save(world)
    monkeypatch.setenv("GMAIL_APP_PASSWORD", "secret")
    now = datetime.now(UTC) + timedelta(seconds=5)
    server.arrived = f"{now:%d-%b-%Y %H:%M:%S} +0000"
    server.mails = [code_mail()]
    code = (CODE % ("<label>Verification code <input></label>", "Verify", QUESTIONS)).split(
        "<script>"
    )[0]
    start = workday().replace(f"form = `{FORM}`", f"form = `{code}`")
    page = site(
        {
            UNSTOP: job_data(),
            UNSTOP_DATA: unstop_data(URL),
            URL: start + f"<script>window.form = `{QUESTIONS}`</script>",
        }
    )
    world.user.replies = {"Choose link": "link", "submit this application": "no"}
    assert launch_app(["--apply", UNSTOP]) == 0
    output = capsys.readouterr().out
    assert f"Created an account at {HOST}." in output
    assert page.locator("#first").input_value() == "Asha"
    # Nobody had to do anything but choose the page and look at the end.
    assert len(world.user.asked) == 2
    assert PASSWORD not in output
    assert "482913" not in output
    assert world.job()["status"] == JobStatus.AWAITING_REVIEW
    with closing(open_database(world.data_dir / DATABASE_NAME)) as conn:
        assert SiteAccounts(conn).state(HOST) is AccountState.CREATED


PORTAL_LOGIN = "https://www.naukri.com/nlogin/login"
PORTAL_HOME = "https://www.naukri.com/mnjuser/homepage"
PORTAL = {
    PORTAL_LOGIN: "<form onsubmit=\"event.preventDefault(); location = '/mnjuser/homepage'\">"
    "<label>Email ID / Username <input></label><label>Password <input type=password></label>"
    "<button>Login</button><button>Use OTP to Login</button></form>",
    PORTAL_HOME: "<p>My profile</p>",
}


def test_a_missing_login_on_a_portal_is_made_without_asking(
    world: World, site: Callable[..., Page], server: MailServer
) -> None:
    save(world)
    world.logged_in = False
    site({**PORTAL, NAUKRI: job_data()})
    world.user.replies = {"submit this application": "no"}
    assert launch_app(["--apply", NAUKRI]) == 0
    assert not [asked for asked in world.user.asked if "Log in" in asked]
    assert world.job()["status"] == JobStatus.AWAITING_REVIEW


def test_a_refused_login_on_a_portal_is_left_to_the_user(
    world: World,
    site: Callable[..., Page],
    server: MailServer,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    save(world)
    world.logged_in = False
    monkeypatch.setattr(browser_commands, "LOGIN_WAIT_SECONDS", 1)
    wrong = PORTAL[PORTAL_LOGIN].replace("location = '/mnjuser/homepage'", "title = 'Wrong'")
    site({PORTAL_LOGIN: wrong, NAUKRI: job_data()})
    assert launch_app(["--apply", NAUKRI]) == 1
    output = capsys.readouterr().out
    assert "did not accept your saved login" in output
    assert "Log in in the browser window" in output
    assert world.job() == {}


def test_a_login_that_ended_is_renewed_while_nobody_is_there(
    world: World, site: Callable[..., Page], server: MailServer
) -> None:
    save(world)
    page = site({**PORTAL, NAUKRI: job_data()})
    # The site sends everybody without a login to its login page.
    page.context.route(
        NAUKRI,
        lambda route: route.fulfill(
            content_type="text/html",
            body=job_data()
            if any("homepage" in tab.url for tab in page.context.pages)
            else f"<script>location = '{PORTAL_LOGIN}'</script>",
        ),
    )
    with closing(open_database(world.data_dir / DATABASE_NAME)) as conn:
        JobStore(conn).record(JobPosting(portal="naukri", url=NAUKRI, title="AI Engineer"))
    assert launch_app(["--prepare"]) == 0
    assert world.user.asked == []
    assert world.job()["company"] == "Acme"


def test_the_user_is_called_where_only_a_phone_number_is_accepted(
    world: World,
    site: Callable[..., Page],
    server: MailServer,
) -> None:
    """They log in with their phone, and the application goes on by itself."""
    save(world)
    page = site(
        {
            UNSTOP: job_data(),
            UNSTOP_DATA: unstop_data(URL),
            URL: f"{PHONE}<script>window.form = `{QUESTIONS}`</script>",
        }
    )

    def log_in(shown: Page) -> str | None:
        shown.evaluate("document.body.innerHTML = window.form")
        return None

    world.user.replies = {
        "Choose link": "link",
        "only lets people in with a phone number": log_in,
        "submit this application": "no",
    }
    assert launch_app(["--apply", UNSTOP]) == 0
    assert any("only lets people in with a phone number" in asked for asked in world.user.asked)
    assert page.locator("#first").input_value() == "Asha"
    assert world.job()["status"] == JobStatus.AWAITING_REVIEW
