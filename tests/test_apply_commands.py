"""The whole flow for one link, with the AI and the resume compiler replaced."""

import contextlib
import json
from collections.abc import Callable
from contextlib import closing
from datetime import UTC, date, datetime, timedelta
from email import message_from_bytes
from email.policy import default
from typing import Any
from urllib.parse import urlencode

import pytest
from playwright.sync_api import Page

from job_copilot import apply_commands, browser_commands, prepare_commands, reply_commands
from job_copilot.automation import assistant, naukri
from job_copilot.automation.browser import WindowClosedError
from job_copilot.browser_commands import PORTAL_LOGINS
from job_copilot.core.application_email import GmailAccount
from job_copilot.core.database import DATABASE_NAME, open_database
from job_copilot.core.jobs import JobPosting, JobStatus, JobStore
from job_copilot.core.mailbox import Mail
from job_copilot.core.settings import Config, save_settings
from job_copilot.core.vault import SessionVault
from job_copilot.main import launch_app
from tests.test_job_page import (
    EASY_APPLY,
    LINKEDIN,
    NAUKRI,
    UNSTOP,
    UNSTOP_DATA,
    job_data,
    unstop_data,
)
from tests.world import World


def press_easy_apply(page: Page) -> str:
    page.locator("#easy").click()
    return ""


def test_linkedin_from_link_to_submitted(world: World, site: Callable[..., Page]) -> None:
    page = site({LINKEDIN: EASY_APPLY})

    def answer(page: Page) -> str:
        page.locator("#rust").fill("0")
        return ""

    def submit(page: Page) -> str:
        assert page.evaluate("window.submitted") == 0
        assert page.evaluate("window.uploads") == 1
        page.locator("#popup button").click()
        return "yes"

    world.user.replies = {
        "Easy Apply": press_easy_apply,
        "Your answers are needed": answer,
        "Did you submit": submit,
    }
    assert launch_app(["--apply", LINKEDIN]) == 0
    # One pause per moment that needs the user, in this order.
    order = ["Easy Apply", "Your answers are needed", "Did you submit"]
    assert len(world.user.asked) == len(order)
    assert all(part in asked for part, asked in zip(order, world.user.asked, strict=True))
    assert world.job()["status"] == JobStatus.APPLIED
    assert (world.job()["company"], world.job()["title"]) == ("Acme", "AI Engineer")
    assert world.ai_calls == ["read", "tailor"]
    assert world.resumes() == 1
    # The search boxes and buttons behind the pop-up were left alone.
    assert page.evaluate("window.stray") is None
    assert page.locator("header input").first.input_value() == ""


def test_a_sent_application_is_noticed(
    world: World, site: Callable[..., Page], capsys: pytest.CaptureFixture[str]
) -> None:
    link = "https://jobs.lever.co/acme/0c1d2e3f-1111-2222-3333-444455556666"
    form = "<label>Email <input></label><label>Favourite tool <input id=tool></label>"
    page = site({link: job_data(), f"{link}/apply": form, f"{link}/thanks": "<p>Done</p>"})

    def submit(tab: Page) -> None:
        tab.locator("#tool").fill("Git")
        world.notice()  # it is looked at while the user types
        tab.goto(f"{link}/thanks")

    world.user.replies = {"Did you submit": submit}
    assert launch_app(["--apply", link]) == 0
    assert world.job()["status"] == JobStatus.APPLIED
    assert "Marked as applied." in capsys.readouterr().out
    # What the user typed is remembered, although the form was gone when they were done.
    with closing(open_database(world.data_dir / DATABASE_NAME)) as conn:
        assert conn.execute("SELECT answer FROM qa_memory").fetchone()["answer"] == "Git"
    assert page.context.pages[-1].url.endswith("/thanks")


def test_answers_that_were_worked_out_are_shown_and_corrections_learned(
    world: World, site: Callable[..., Page], capsys: pytest.CaptureFixture[str]
) -> None:
    link = "https://jobs.lever.co/acme/0c1d2e3f-1111-2222-3333-444455556666"
    question = "Office in Pune, three days?"
    form = f"<label>Email <input></label><label>{question} <input id=office></label>"
    page = site({link: job_data(), f"{link}/apply": form})
    world.worked_out = {question: "Yes"}

    def correct(tab: Page) -> str:
        assert tab.locator("#office").input_value() == "Yes"
        tab.locator("#office").fill("Two days")
        return "no"

    world.user.replies = {"Did you submit": correct}
    assert launch_app(["--apply", link]) == 0
    output = capsys.readouterr().out
    assert (
        f"please check these, which come from your earlier answers:\n    {question}: Yes" in output
    )
    with closing(open_database(world.data_dir / DATABASE_NAME)) as conn:
        [saved] = conn.execute("SELECT question, answer FROM qa_memory").fetchall()
    assert tuple(saved) == (question, "Two days")
    assert page.url.endswith("/apply")


def test_a_site_that_sends_at_once_is_noticed(world: World, site: Callable[..., Page]) -> None:
    page = site({NAUKRI: job_data() + "<button type=button>Apply</button>"})

    def press(tab: Page) -> None:
        tab.evaluate("document.body.append('You have successfully applied to this job')")

    world.user.replies = {"press Apply": press}
    assert launch_app(["--apply", NAUKRI]) == 0
    assert world.job()["status"] == JobStatus.APPLIED
    assert not any("Did you submit" in question for question in world.user.asked)
    assert page.url == NAUKRI


def test_the_same_job_is_not_applied_to_twice(
    world: World, site: Callable[..., Page], capsys: pytest.CaptureFixture[str]
) -> None:
    site({NAUKRI: job_data(), LINKEDIN: job_data()})
    world.user.replies = {"Did you submit": "yes"}
    assert launch_app(["--apply", NAUKRI]) == 0
    world.ai_calls.clear()
    # The same job on the other portal.
    assert launch_app(["--apply", LINKEDIN]) == 0
    assert "already applied" in capsys.readouterr().out
    assert world.ai_calls == []


def test_naukri_is_never_filled_or_clicked(
    world: World, site: Callable[..., Page], capsys: pytest.CaptureFixture[str]
) -> None:
    button = "<button type=button onclick='window.sent = 1'>Apply</button><input aria-label=Email>"
    page = site({NAUKRI: job_data() + button})
    world.user.replies = {"Did you submit": "no"}
    assert launch_app(["--apply", NAUKRI]) == 0
    assert page.evaluate("window.sent") is None
    assert page.locator("input").input_value() == ""
    assert world.job()["status"] == JobStatus.AWAITING_REVIEW
    assert "profile" in capsys.readouterr().out + " ".join(world.user.asked)


@pytest.mark.parametrize("found", [True, False])
def test_the_tailored_resume_can_replace_the_one_on_naukri(
    world: World, site: Callable[..., Page], monkeypatch: pytest.MonkeyPatch, found: bool
) -> None:
    monkeypatch.setattr(naukri, "UPLOAD_WAIT_MS", 500)
    site(
        {
            NAUKRI: job_data(),
            naukri.PROFILE_PAGE: "<input type=file id=photo>"
            + (
                "<div class=resume-upload-container><input type=file hidden></div>" if found else ""
            ),
        }
    )
    uploaded: list[str | None] = []

    def check(page: Page) -> str:
        assert page.url == naukri.PROFILE_PAGE
        names = "[...document.querySelectorAll('input')].map(i => i.files[0]?.name ?? null)"
        uploaded.extend(page.evaluate(names))
        return ""

    def press(page: Page) -> str:
        assert page.url == NAUKRI
        return ""

    world.user.replies = {"Replace it": "yes", "in the browser window yourself": check}
    world.user.replies |= {"press Apply": press}
    assert launch_app(["--apply", NAUKRI]) == 0
    assert uploaded == ([] if found else [None])  # the user is only needed if it failed


def test_the_naukri_profile_is_updated_without_asking_once_the_user_says_always(
    world: World, site: Callable[..., Page], monkeypatch: pytest.MonkeyPatch
) -> None:
    site({NAUKRI: job_data()})
    done: list[str] = []
    monkeypatch.setattr(
        apply_commands, "replace_profile_resume", lambda c, *_: done.append(c.new_page().url)
    )
    world.user.replies = {"Replace it": "always"}
    for _ in range(2):
        assert launch_app(["--apply", NAUKRI]) == 0
    assert len(done) == 2
    assert len([q for q in world.user.asked if "Replace it" in q]) == 1


def test_apply_can_lead_to_the_companys_own_form(world: World, site: Callable[..., Page]) -> None:
    form = "https://jobs.lever.co/acme/1/apply"
    link = f"<a id=out target=_blank href='{form}'>Apply on company site</a>"
    page = site({NAUKRI: job_data() + link, form: "<label>Email <input></label>"})

    def go(page: Page) -> str:
        with page.expect_popup():
            page.locator("#out").click()
        return ""

    world.user.replies = {"press Apply": go, "Did you submit": "yes"}
    assert launch_app(["--apply", NAUKRI]) == 0
    assert page.context.pages[-1].locator("input").input_value() == "asha@example.com"


def test_a_form_with_its_own_address_is_opened_without_asking(
    world: World, site: Callable[..., Page]
) -> None:
    link = "https://jobs.lever.co/acme/0c1d2e3f-1111-2222-3333-444455556666"
    page = site({link: job_data(), f"{link}/apply": "<label>Email <input></label>"})
    world.user.replies = {"Did you submit": "yes"}
    assert launch_app(["--apply", link]) == 0
    assert page.context.pages[-1].locator("input").input_value() == "asha@example.com"
    assert len(world.user.asked) == 1
    assert world.job()["status"] == JobStatus.APPLIED


def test_jobs_of_watched_companies_are_gone_through_too(
    world: World, site: Callable[..., Page]
) -> None:
    link = "https://jobs.lever.co/acme/0c1d2e3f-1111-2222-3333-444455556666"
    page = site({link: job_data(), f"{link}/apply": "<label>Email <input></label>"})
    world.logged_in = False  # company sites need no login
    with closing(open_database(world.data_dir / DATABASE_NAME)) as conn:
        JobStore(conn).record(JobPosting(portal="lever", url=link, title="AI Engineer"))
        conn.execute("UPDATE jobs SET created_at = '2026-01-01T00:00:00+00:00'")
    world.user.replies = {"Did you submit": "yes"}
    assert launch_app(["--next"]) == 0
    assert len(world.user.asked) == 1  # nothing but the check before it is sent
    emails = [p.locator("input").input_value() for p in page.context.pages if "lever" in p.url]
    assert emails == ["asha@example.com"]
    assert world.job()["status"] == JobStatus.APPLIED


def test_a_job_can_be_left_out_while_its_form_is_open(
    world: World, site: Callable[..., Page]
) -> None:
    link = "https://jobs.lever.co/acme/0c1d2e3f-1111-2222-3333-444455556666"
    site({link: job_data(), f"{link}/apply": "<label>Email <input></label>"})
    world.user.replies = {"Did you submit": "unwanted"}
    assert launch_app(["--apply", link]) == 0
    assert world.job()["status"] == JobStatus.SKIPPED_BY_USER


def test_pressing_apply_is_noticed(world: World, site: Callable[..., Page]) -> None:
    dialog = "<div role=dialog aria-modal=true><label>Email <input id=email></label></div>"
    page = site({LINKEDIN: job_data()})

    def press(tab: Page) -> None:
        assert world.notice() is None
        tab.evaluate("html => document.body.insertAdjacentHTML('beforeend', html)", dialog)

    world.user.replies = {"Easy Apply": press, "Did you submit": "no"}
    assert launch_app(["--apply", LINKEDIN]) == 0
    assert page.locator("#email").input_value() == "asha@example.com"


EMAIL_PAGE = "<p>To apply, send your resume to <a href='mailto:jobs@acme.com'>us</a>.</p><input>"


def test_a_login_at_an_employer_is_kept_for_the_next_time(
    world: World, site: Callable[..., Page], monkeypatch: pytest.MonkeyPatch
) -> None:
    form = "https://acme.wd1.myworkdayjobs.com/Careers/job/AI-Engineer_R-7/apply/applyManually"
    site({LINKEDIN: job_data(), form: "<label>Password <input type=password></label>"})
    saved: list[str] = []
    monkeypatch.setattr(SessionVault, "save", lambda _, key, state: saved.append(key))

    def go(tab: Page) -> str:
        tab.goto(form)
        return ""

    def log_in(tab: Page) -> str:
        assert "acme.wd1.myworkdayjobs.com" not in saved
        tab.set_content("<label>First Name <input id=first></label>")
        return ""

    world.user.replies = {"Easy Apply": go, "to log in": log_in, "submit this application": "no"}
    assert launch_app(["--apply", LINKEDIN]) == 0
    assert "acme.wd1.myworkdayjobs.com" in saved


def test_a_company_page_that_wants_an_email_gets_one_with_the_resume(
    world: World, site: Callable[..., Page], capsys: pytest.CaptureFixture[str]
) -> None:
    page = "https://acme.example.com/careers"
    site({LINKEDIN: job_data(), page: EMAIL_PAGE})

    def go(tab: Page) -> str:
        tab.goto(page)
        return ""

    world.user.replies = {"Easy Apply": go}
    assert launch_app(["--apply", LINKEDIN]) == 0
    [saved] = (world.data_dir / "emails").glob("*.eml")
    email = message_from_bytes(saved.read_bytes(), policy=default)
    assert email["To"] == "jobs@acme.com"
    assert email["Subject"] == "Application for AI Engineer - Asha Rao"
    [attachment] = email.iter_attachments()
    assert attachment.get_filename() == "Asha_Rao_Resume.pdf"
    assert attachment.get_content() == b"%PDF-1.4 test"
    assert str(saved) in capsys.readouterr().out
    assert len(world.user.asked) == 1
    assert world.job()["status"] == JobStatus.AWAITING_REVIEW  # the user still sends it


def test_an_email_named_in_the_description_is_offered(
    world: World, site: Callable[..., Page], monkeypatch: pytest.MonkeyPatch
) -> None:
    site({NAUKRI: job_data(description="<p>Python. Send your CV to hr@acme.com</p>")})
    monkeypatch.setenv("GMAIL_APP_PASSWORD", "test")
    drafts: list[Any] = []
    monkeypatch.setattr(apply_commands, "save_gmail_draft", lambda *a: drafts.append(a))
    world.user.replies = {"Choose email": "email"}
    assert launch_app(["--apply", NAUKRI]) == 0
    [(account, email)] = drafts
    assert (account.address, email["To"]) == ("asha@example.com", "hr@acme.com")
    assert not (world.data_dir / "emails").exists()
    assert world.job()["status"] == JobStatus.AWAITING_REVIEW


def test_a_link_that_does_not_suit_is_told_why(
    world: World, site: Callable[..., Page], capsys: pytest.CaptureFixture[str]
) -> None:
    site({NAUKRI: job_data(title="Plumber")})
    assert launch_app(["--apply", NAUKRI]) == 0
    told = capsys.readouterr().out
    assert "TITLE_MISMATCH" in told and "you asked for it yourself" in told


def test_a_link_the_user_gave_goes_on_even_if_it_does_not_suit(
    world: World, site: Callable[..., Page]
) -> None:
    site({NAUKRI: job_data(title="Plumber")})
    world.user.replies = {"Did you submit": "yes"}
    assert launch_app(["--apply", NAUKRI]) == 0
    assert world.ai_calls == ["read", "tailor"]
    assert world.job()["status"] == JobStatus.APPLIED


def test_a_job_older_than_the_limit_is_always_skipped(
    world: World, site: Callable[..., Page], capsys: pytest.CaptureFixture[str]
) -> None:
    save_settings(
        world.data_dir / "config.json", Config(job_titles=["AI Engineer"], posted_within_hours=24)
    )
    old = date.today() - timedelta(days=2)
    site({NAUKRI: job_data(datePosted=old.isoformat())})
    assert launch_app(["--apply", NAUKRI]) == 0
    assert "TOO_OLD" in capsys.readouterr().out
    assert world.user.asked == []
    assert world.ai_calls == []


def test_a_started_application_can_go_on_after_the_limit(
    world: World, site: Callable[..., Page], capsys: pytest.CaptureFixture[str]
) -> None:
    old = date.today() - timedelta(days=2)
    site({NAUKRI: job_data(datePosted=old.isoformat())})
    world.user.replies = {"Did you submit": "no"}
    assert launch_app(["--apply", NAUKRI]) == 0
    assert world.job()["status"] == JobStatus.AWAITING_REVIEW
    save_settings(
        world.data_dir / "config.json", Config(job_titles=["AI Engineer"], posted_within_hours=24)
    )
    world.user.asked.clear()
    assert launch_app(["--apply", NAUKRI]) == 0
    assert "TOO_OLD" in capsys.readouterr().out  # the reason is told
    assert any("press Apply in the browser window" in asked for asked in world.user.asked)


def test_only_a_few_applications_a_day_are_started_per_portal(
    world: World, site: Callable[..., Page], capsys: pytest.CaptureFixture[str]
) -> None:
    limits = {"max_applications_per_day": 1, "max_applications_per_day_by_site": {}}
    save_settings(
        world.data_dir / "config.json", Config(job_titles=["Engineer"]).model_copy(update=limits)
    )
    second = NAUKRI + "9"
    site(
        {
            NAUKRI: job_data(),
            second: job_data(title="ML Engineer"),
            LINKEDIN: job_data(title="Data Engineer"),
        }
    )
    assert launch_app(["--apply", NAUKRI]) == 0
    world.ai_calls.clear()
    assert launch_app(["--apply", second]) == 1
    assert "1 application" in capsys.readouterr().out
    assert world.ai_calls == []
    # The other portal has its own count, and a started application can be continued.
    assert launch_app(["--apply", LINKEDIN]) == 0
    assert launch_app(["--apply", NAUKRI]) == 0


def test_an_unfinished_application_goes_on_without_asking(
    world: World, site: Callable[..., Page]
) -> None:
    site({NAUKRI: job_data()})
    assert launch_app(["--apply", NAUKRI]) == 0
    assert world.job()["status"] == JobStatus.AWAITING_REVIEW
    world.ai_calls.clear()
    world.user.replies = {"Did you submit": "yes"}
    assert launch_app(["--apply", NAUKRI]) == 0
    assert world.job()["status"] == JobStatus.APPLIED
    assert world.ai_calls == []


def test_a_closed_window_still_asks_whether_it_was_submitted(
    world: World, site: Callable[..., Page]
) -> None:
    site({NAUKRI: job_data()})

    def close(page: Page) -> str:
        page.context.close()
        return ""

    world.user.replies = {"press Apply": close, "Did you submit": "yes"}
    assert launch_app(["--apply", NAUKRI]) == 0
    assert world.job()["status"] == JobStatus.APPLIED


@pytest.mark.parametrize(
    ("link", "html"), [(LINKEDIN, "<a href=x>Join now</a>"), (NAUKRI, "<a href=x>Register</a>")]
)
def test_it_needs_a_login(
    world: World,
    site: Callable[..., Page],
    capsys: pytest.CaptureFixture[str],
    link: str,
    html: str,
) -> None:
    site({link: job_data() + html})
    for saved in (False, True):  # never logged in, or logged out again by the site
        world.logged_in = saved
        assert launch_app(["--apply", link]) == 1
        assert "--login" in capsys.readouterr().out
    assert world.ai_calls == []


@pytest.mark.parametrize("was_logged_in", [False, True])
def test_the_user_can_log_in_on_the_way(
    world: World, site: Callable[..., Page], monkeypatch: pytest.MonkeyPatch, was_logged_in: bool
) -> None:
    """Never logged in before, or logged out again by the site."""
    login, home = PORTAL_LOGINS["naukri"], "https://www.naukri.com/mnjuser/homepage"
    enter = f"document.cookie = 'in=1; path=/'; setTimeout(() => location = '{home}', 300)"
    leave = "if (document.cookie.includes('in=1')) document.querySelector('a').remove()"
    page = site(
        {
            login: f"<input type=password><script>{enter}</script>",
            home: "<p>My profile</p>",
            NAUKRI: f"{job_data()}<a href=x>Register</a><script>{leave}</script>",
        }
    )
    page.context.clear_cookies()
    monkeypatch.setattr(browser_commands, "LOGIN_SETTLE_SECONDS", 1)
    saved: list[str] = []
    monkeypatch.setattr(SessionVault, "save", lambda _, key, state: saved.append(key))
    world.logged_in = was_logged_in
    world.user.replies = {"Log in now?": "yes", "submit this application": "no"}
    assert launch_app(["--apply", NAUKRI]) == 0
    assert [q for q in world.user.asked if "Log in now?" in q] == [world.user.asked[0]]
    assert saved[0] == "naukri"
    assert world.ai_calls == ["read", "tailor"]
    assert world.job()["status"] == JobStatus.AWAITING_REVIEW


ELSEWHERE = "https://forms.acme.example.com/ai-engineer"


@pytest.mark.parametrize("choice", ["link", "form"])
def test_an_advert_can_ask_to_apply_on_another_page(
    world: World, site: Callable[..., Page], choice: str
) -> None:
    advert = job_data(description=f"<p>Python. Apply here first: {ELSEWHERE}</p>")
    page = site({LINKEDIN: advert, ELSEWHERE: "<label>Email <input id=email></label>"})
    world.user.replies = {"Choose link": choice, "submit this application": "no"}
    assert launch_app(["--apply", LINKEDIN]) == 0
    [question] = [q for q in world.user.asked if "Choose link" in q]
    assert ELSEWHERE in question
    if choice == "link":
        assert page.url == ELSEWHERE
        assert page.locator("#email").input_value() == "asha@example.com"
    else:
        assert page.url == LINKEDIN


def test_a_job_on_unstop_can_lead_to_the_company(
    world: World, site: Callable[..., Page], capsys: pytest.CaptureFixture[str]
) -> None:
    form = "https://jobs.lever.co/acme/0f8fad5b-d9cb-469f-a165-70867728950e"
    contents = {UNSTOP: job_data(), UNSTOP_DATA: unstop_data(form)}
    page = site(contents | {f"{form}/apply": "<label>Email <input id=email></label>"})
    world.user.replies = {"submit this application": "no"}
    assert launch_app(["--apply", UNSTOP]) == 0
    assert f"Acme takes applications on its own page:\n{form}" in capsys.readouterr().out
    assert len(world.user.asked) == 1
    # Straight to the form, where the address of the job tells it.
    assert page.url == f"{form}/apply"
    assert page.locator("#email").input_value() == "asha@example.com"


@pytest.mark.parametrize("portal", [LINKEDIN, NAUKRI])
def test_a_portal_job_leads_through_the_companys_advert_to_its_form(
    world: World, site: Callable[..., Page], portal: str
) -> None:
    advert = "https://careers.acme.example.com/jobs/7"
    leave = "https://www.linkedin.com/safety/go/?" + urlencode({"url": advert})
    data = "https://www.naukri.com/jobapi/v4/job/171226930212"
    on_portal = {
        LINKEDIN: f"<a href='{leave}'>Apply</a>",
        NAUKRI: f"<script>fetch('{data}')</script>",
    }
    pages = {
        portal: job_data() + on_portal[portal],
        data: json.dumps({"jobDetails": {"applyRedirectUrl": advert}}),
        # The address in the footer is for other questions.
        advert: f"<a href='{advert}/form'>Apply now</a><p>To apply, write to help@acme.example.com",
        f"{advert}/form": "<label>Email <input id=email></label><button>Submit</button>",
    }
    page = site({key: pages[key] for key in (portal, data, advert, f"{advert}/form")})
    world.user.replies = {"submit this application": "no"}
    assert launch_app(["--apply", portal]) == 0
    assert len(world.user.asked) == 1  # the portal's own Apply button leads there
    assert page.url == f"{advert}/form"
    assert page.locator("#email").input_value() == "asha@example.com"
    # Naukri's own profile and any email have nothing to do with it.
    assert not [q for q in world.user.asked if "Replace it" in q or "Prepare the email" in q]
    assert world.job()["status"] == JobStatus.AWAITING_REVIEW


@pytest.mark.parametrize("closes_late", [False, True])
def test_a_job_that_is_gone_at_the_company_ends_by_itself(
    world: World,
    site: Callable[..., Page],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    closes_late: bool,
) -> None:
    gone = "<h1>Sorry, this job is no longer available</h1><label>Email <input id=email></label>"
    page = site({UNSTOP: job_data(), UNSTOP_DATA: unstop_data(ELSEWHERE), ELSEWHERE: gone})
    world.user.replies = {"Choose link": "link"}
    if closes_late:  # it was still open when its description was read
        monkeypatch.setattr(prepare_commands, "read_company_text", lambda *_: "Python")
    assert launch_app(["--apply", UNSTOP]) == 0
    assert page.url == (ELSEWHERE if closes_late else UNSTOP)
    if closes_late:
        assert page.locator("#email").input_value() == ""
    assert world.job()["status"] == JobStatus.FAILED
    told = 'This job is closed: "Sorry, this job is no longer available"'
    assert world.job()["reason_detail"].endswith(told)
    assert world.user.asked == []
    assert "Going on with the next job" in capsys.readouterr().out


LEVER = "https://jobs.lever.co/acme/0c1d2e3f-1111-2222-3333-44445555666%d"
LOGIN = """<label>Email <input></label><label>Password <input type=password></label>
<button onclick="document.body.innerHTML = '<p>This role is no longer accepting applications as it \
has been filled or closed. However, we encourage you to explore other jobs.</p>'">Go</button>"""
SENDS = """<label>Email <input></label><label>City <input></label>
<button onclick="document.body.innerHTML = '%s'">Submit</button>"""


def submit(page: Page) -> None:
    page.locator("button").click()


def found(world: World, count: int) -> None:
    with closing(open_database(world.data_dir / DATABASE_NAME)) as conn:
        for number in range(count):
            job = JobPosting(
                portal="lever", url=LEVER % number, title=f"AI Engineer {number}", company="Acme"
            )
            JobStore(conn).record(job)


def results(world: World) -> list[str]:
    with closing(open_database(world.data_dir / DATABASE_NAME)) as conn:
        return [row["status"] for row in conn.execute("SELECT status FROM jobs ORDER BY id")]


def test_ended_applications_lead_to_the_next_job_without_a_question(
    world: World, site: Callable[..., Page], capsys: pytest.CaptureFixture[str]
) -> None:
    """Closed after the login, refused, sent, gone and a site that is down."""
    forms = {
        0: LOGIN,
        1: SENDS % "<p>You are not eligible to apply for this job.</p>",
        2: SENDS % "<h1>Thank you for applying!</h1>",
        3: "<h1>Page not found</h1>",
    }
    pages = {LEVER % number: job_data(url=LEVER % number) for number in range(5)}
    site(pages | {f"{LEVER % number}/apply": form for number, form in forms.items()})
    found(world, 5)
    world.user.replies = {"Make a resume": "yes", "log in": submit, "Did you submit": submit}
    assert launch_app(["--next"]) == 0
    failed, sent = JobStatus.FAILED, JobStatus.APPLIED
    assert results(world) == [failed, failed, sent, failed, failed]
    assert not [question for question in world.user.asked if "Continue with the next" in question]
    output = capsys.readouterr().out
    for words in (
        'This job is closed: "This role is no longer accepting applications',
        'The site did not take the application: "You are not eligible',
        'Sent: "Thank you for applying"',
        'This job is closed: "Page not found"',
        'The site does not work: "It does not answer"',
    ):
        assert words in output


@pytest.mark.parametrize("answer", ["skip", None, "stop"])
def test_a_site_that_lets_nobody_in_does_not_hold_up_the_others(
    world: World,
    site: Callable[..., Page],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    answer: str | None,
) -> None:
    """Also if nobody answers, which is None here."""
    monkeypatch.setattr(browser_commands, "CHECK_PATIENCE_SECONDS", 0)
    other = "https://jobs.ashbyhq.com/other/0c1d2e3f-1111-2222-3333-444455556667"
    check = "<title>Just a moment...</title>"
    monkeypatch.setattr(assistant, "CHECK_WAIT_SECONDS", 0)
    site({LEVER % 0: check, LEVER % 1: check, other: "<p>This job is no longer available.</p>"})
    with closing(open_database(world.data_dir / DATABASE_NAME)) as conn:
        older = datetime.now(UTC) - timedelta(hours=2)  # so it is visited last
        JobStore(conn).record(
            JobPosting(
                portal="ashby", url=other, title="AI Engineer 2", company="B", posted_at=older
            )
        )
    found(world, 2)
    world.user.replies = {"checking for robots": answer}
    assert launch_app(["--next"]) == (1 if answer == "stop" else 0)
    waiting = JobStatus.DISCOVERED
    last = waiting if answer == "stop" else JobStatus.FAILED
    assert results(world) == [last, waiting, waiting]
    assert len(world.user.asked) == 1  # not once more for the same site
    assert ("left for later" in capsys.readouterr().out) == (answer != "stop")


SHUT = "<title>Attention Required! | Cloudflare</title><h1>Sorry, you have been blocked</h1>"
CHECK = "<title>Attention Required!</title><p>Complete the security check to go on.</p>"


@pytest.mark.parametrize("is_check", [False, True])
def test_a_company_that_lets_nobody_in_does_not_hold_up_the_next_job(
    world: World,
    site: Callable[..., Page],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    is_check: bool,
) -> None:
    """At once if there is nothing to do about it, and otherwise once nobody did the check."""
    monkeypatch.setattr(assistant, "CHECK_PATIENCE_SECONDS", 0)
    page = SHUT if not is_check else CHECK
    site({UNSTOP: job_data(), UNSTOP_DATA: unstop_data(ELSEWHERE), ELSEWHERE: page})
    world.user.replies = {"checking for robots": None}
    assert launch_app(["--apply", UNSTOP]) == 0
    assert world.job()["status"] == JobStatus.FAILED
    told = "Its check for robots was not passed" if is_check else "Sorry, you have been blocked"
    assert world.job()["reason_detail"] == f'The site did not let this computer in: "{told}"'
    assert len(world.user.asked) == is_check  # never whether it was submitted
    output = capsys.readouterr().out
    assert "Going on with the next job" in output
    assert "nothing to do with you" in output


def test_a_check_in_the_middle_of_an_application_waits_for_the_user(
    world: World, site: Callable[..., Page], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Giving up would close the page and lose what was filled in."""
    monkeypatch.setattr(assistant, "CHECK_PATIENCE_SECONDS", 0)
    link = "https://jobs.example.com/apply/7"
    show = f"document.title = 'Attention Required!'; document.body.innerHTML = '{'<p>Check</p>'}'"
    step = f'<label>Email <input></label><button type=button onclick="{show}">Next</button>'
    site({link: job_data() + step})
    waited: list[bool] = []

    def ask(
        _: Page | None, question: str, choices: object = (), notice: Any = None, **__: Any
    ) -> str:
        if "checking for robots" in question:
            waited.append(notice() is None)
        return "no" if "submit" in question else "yes"

    monkeypatch.setattr(browser_commands, "ask_user", ask)
    monkeypatch.setattr(apply_commands, "ask_user", ask)
    assert launch_app(["--apply", link]) == 0
    assert waited == [True]
    assert world.job()["status"] == JobStatus.AWAITING_REVIEW


def test_a_lost_connection_does_not_close_jobs(world: World, site: Callable[..., Page]) -> None:
    site({"https://start.example.com/again": ""})
    found(world, 3)
    assert launch_app(["--next"]) != 0
    assert results(world) == [JobStatus.DISCOVERED] * 3


def test_a_job_that_is_closed_on_its_own_page_is_left_out(
    world: World, site: Callable[..., Page], capsys: pytest.CaptureFixture[str]
) -> None:
    link = LEVER % 0
    site({link: "<p>This job is no longer available.</p>"})
    found(world, 1)
    assert launch_app(["--apply", link]) == 0
    assert results(world) == [JobStatus.FAILED]
    assert "Going on with the next job" in capsys.readouterr().out
    assert world.user.asked == []


class Letterbox:
    def __init__(self, *mails: Mail) -> None:
        self.mails = mails

    def since(self, _: datetime) -> list[Mail]:
        return list(self.mails)


@pytest.mark.parametrize("arrives", [True, False])
def test_an_email_can_confirm_it_after_the_window_was_closed(
    world: World,
    site: Callable[..., Page],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    arrives: bool,
) -> None:
    link = LEVER % 0
    site({link: job_data(), f"{link}/apply": SENDS % ""})
    subject = "Thank you for applying to Acme"
    mail = Mail("1", "Acme", "no-reply@acme.com", subject, subject, datetime.now(UTC))
    box = Letterbox(*[mail] * arrives)
    account = GmailAccount("asha@example.com", "secret")
    monkeypatch.setattr(reply_commands, "load_gmail_account", lambda *_: account)
    monkeypatch.setattr(reply_commands, "open_inbox", lambda _: contextlib.nullcontext(box))
    monkeypatch.setattr(apply_commands, "CLOSED_WAIT_SECONDS", 0)
    windows: list[Page] = []

    def ask(page: Page | None, question: str, *others: Any, **more: Any) -> str:
        if "Did you submit" in question and page and not windows:
            windows.append(page)
            page.context.close()
            raise WindowClosedError
        return world.user(page, question, *others, **more)

    monkeypatch.setattr(apply_commands, "ask_user", ask)
    world.user.replies = {"Did you submit": None}
    assert launch_app(["--apply", link]) == 0
    assert world.job()["status"] == (JobStatus.APPLIED if arrives else JobStatus.AWAITING_REVIEW)
    output = capsys.readouterr().out
    assert ("Acme wrote: Thank you for applying to Acme" in output) is arrives
    assert ("stays under To confirm" in output) is not arrives


def test_quick_apply_on_unstop_may_send_at_once(world: World, site: Callable[..., Page]) -> None:
    site({UNSTOP: job_data(), UNSTOP_DATA: unstop_data(None)})
    world.user.replies = {"submit this application": "no"}
    assert launch_app(["--apply", UNSTOP]) == 0
    [question] = [q for q in world.user.asked if "Quick Apply" in q]
    assert "as soon as you press Quick Apply" in question
    assert "Choose link" not in question


def test_without_confirmed_points_the_job_is_only_checked(
    world: World, site: Callable[..., Page], capsys: pytest.CaptureFixture[str]
) -> None:
    site({LINKEDIN: EASY_APPLY})
    path = world.data_dir / "base_resumes" / "main.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["experience"][0]["confirmed"] = False
    path.write_text(json.dumps(data), encoding="utf-8")
    assert launch_app(["--apply", LINKEDIN]) == 1
    output = capsys.readouterr().out
    assert "PROCEED" in output
    assert "--confirm-points" in output
    assert world.ai_calls == ["read"]
    assert launch_app(["--next"]) == 1
    assert "--confirm-points" in capsys.readouterr().out


def test_an_email_address_does_not_hide_the_companys_page(
    world: World, site: Callable[..., Page], capsys: pytest.CaptureFixture[str]
) -> None:
    advert = job_data(description="Python, SQL. To apply, write to jobs@acme.example.com")
    leave = "https://www.linkedin.com/safety/go/?" + urlencode({"url": ELSEWHERE})
    page = site(
        {
            LINKEDIN: advert + f"<a href='{leave}'>Apply</a>",
            ELSEWHERE: "<label>Email <input id=email></label><button>Submit</button>",
        }
    )
    world.user.replies = {"submit this application": "no"}
    assert launch_app(["--apply", LINKEDIN]) == 0
    assert "jobs@acme.example.com" in capsys.readouterr().out
    assert page.url == ELSEWHERE
    assert len(world.user.asked) == 1


@pytest.mark.parametrize("choice", ["link", "email", "form"])
def test_an_unknown_link_in_an_advert_is_not_opened_unasked(
    world: World, site: Callable[..., Page], choice: str
) -> None:
    text = f"<p>Python. Apply here first: {ELSEWHERE} or write to jobs@acme.example.com</p>"
    page = site({LINKEDIN: job_data(description=text), ELSEWHERE: "<label>Email <input></label>"})
    world.user.replies = {"Choose link": choice, "submit this application": "no"}
    assert launch_app(["--apply", LINKEDIN]) == 0
    question = world.user.asked[0]
    assert ELSEWHERE in question and "jobs@acme.example.com" in question
    assert (page.url == ELSEWHERE) is (choice == "link")
    assert (world.data_dir / "emails").exists() is (choice == "email")


@pytest.mark.parametrize("is_sent", [False, True])
def test_it_goes_on_when_the_last_step_was_not_the_last_one(
    world: World,
    site: Callable[..., Page],
    monkeypatch: pytest.MonkeyPatch,
    is_sent: bool,
) -> None:
    link = "https://jobs.example.com/apply/7"
    fields = "".join(f"<label>{q} <input></label>" for q in ("Phone", "City", "GitHub"))
    thanks = "<h1>Thank you for applying!</h1>" * is_sent
    further = f"<main>{thanks}{fields}<button>Submit</button></main>"
    # This button only appears once the user has opened something, so the first step looks final.
    page = site({link: job_data() + "<label>Email* <input></label>", f"{link}/2": further})
    waits = 0

    def ask(
        tab: Page | None, question: str, choices: object = (), notice: Any = None, **_: Any
    ) -> str:
        nonlocal waits
        world.user.asked.append(question)
        if "submit this application" not in question:
            return "yes"
        waits += 1
        assert tab and notice and notice() is None
        if waits > 1:
            return "no"
        tab.goto(f"{link}/2")
        return str(notice())

    monkeypatch.setattr(apply_commands, "ask_user", ask)
    assert launch_app(["--apply", link]) == 0
    filled = [box.input_value() for box in page.locator("main input").all()]
    if is_sent:  # what a page shows after sending is none of our business
        assert (waits, filled) == (1, ["", "", ""])
        assert world.job()["status"] == JobStatus.APPLIED
    else:
        assert waits == 2
        assert all(filled)
        assert world.job()["status"] == JobStatus.AWAITING_REVIEW


def test_a_company_page_without_a_form_gets_the_email_of_the_description(
    world: World, site: Callable[..., Page]
) -> None:
    link = "https://jobs.example.com/ai-engineer"
    site({link: job_data(description="Python. To apply, write to jobs@acme.example.com")})
    assert launch_app(["--apply", link]) == 0
    assert len(list((world.data_dir / "emails").glob("*.eml"))) == 1
    assert world.user.asked == []
    assert world.job()["status"] == JobStatus.AWAITING_REVIEW
