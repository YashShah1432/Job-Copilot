"""Checking jobs and making resumes ahead of time. The AI and the compiler are replaced."""

import os
import re
import time
from collections.abc import Callable
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from playwright.sync_api import Page

from job_copilot import prepare_commands
from job_copilot.ai.client import InvalidAnswerError
from job_copilot.core.budget import DailyBudgetReachedError
from job_copilot.core.database import DATABASE_NAME, open_database, utc_text
from job_copilot.core.jobs import CLOSED_MEANWHILE, JobPosting, JobStatus, JobStore
from job_copilot.core.requirements import AnyOfSkills, Experience, Requirements
from job_copilot.core.resume import Resume
from job_copilot.core.settings import Config, save_settings
from job_copilot.main import launch_app
from tests.resume_data import RESUME
from tests.test_company_text import WORK
from tests.test_job_page import job_data
from tests.world import World

KEY = "0c1d2e3f-1111-2222-3333-44445555666"
TEXT = "We need Python and a bachelor's degree. You build agents for our customers all day."


def lever(number: int) -> str:
    return f"https://jobs.lever.co/acme{number}/{KEY}{number}"


def found(world: World, *titles: str, text: str | None = TEXT) -> None:
    """Jobs of watched companies, whose text came with the list."""
    with closing(open_database(world.data_dir / DATABASE_NAME)) as conn:
        store = JobStore(conn)
        for number, title in enumerate(titles):
            url = lever(number)
            company = f"Acme {number}"
            job = store.record(JobPosting(portal="lever", url=url, title=title, company=company))
            if text:
                store.keep_description(job.job_id, f"{text} {number}")


def statuses(world: World) -> list[str]:
    with closing(open_database(world.data_dir / DATABASE_NAME)) as conn:
        return [row["status"] for row in conn.execute("SELECT status FROM jobs ORDER BY id")]


@pytest.fixture
def no_visits(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*_: object) -> None:
        raise AssertionError("A page was opened.")

    monkeypatch.setattr(prepare_commands, "open_page", refuse)


@pytest.mark.usefixtures("no_visits")
def test_jobs_with_a_known_text_are_prepared_without_a_browser(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    config = Config(job_titles=["AI Engineer"], resumes_in_advance=2)
    save_settings(world.data_dir / "config.json", config)
    found(world, "AI Engineer, Search and Ads", "AI Engineer", "AI Engineer, Chat")
    assert launch_app(["--prepare"]) == 0
    assert statuses(world) == [JobStatus.READY] * 3
    assert world.resumes() == 2
    assert world.user.asked == []
    output = capsys.readouterr().out
    assert "2 job(s) are checked and have a resume." in output
    # The best ones got the resumes.
    assert "Making a resume for AI Engineer, Acme 1" in output
    assert "Making a resume for AI Engineer, Chat, Acme 2" in output

    world.ai_calls.clear()
    assert launch_app(["--prepare"]) == 0
    assert world.ai_calls == []  # everything is there already


@pytest.mark.usefixtures("no_visits")
def test_an_almost_empty_advert_is_left_out(
    world: World, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    found(world, "AI Engineer", text="AI Engineer. Remote. Pay: up to 35,000")
    monkeypatch.setattr(prepare_commands, "JobReader", lambda _: lambda _: Requirements())
    assert launch_app(["--prepare"]) == 0
    assert statuses(world) == ["SKIPPED_FILTER"]
    assert world.resumes() == 0
    assert "SKIP: NOTHING_STATED" in capsys.readouterr().out


def test_applying_uses_the_prepared_resume(world: World, site: Callable[..., Page]) -> None:
    found(world, "AI Engineer")
    assert launch_app(["--prepare"]) == 0
    assert world.ai_calls == ["read", "tailor"]
    start = "https://start.example.com/again"
    page = site(
        {
            start: "<p>Start</p>",
            lever(0): job_data(title="AI Engineer"),
            f"{lever(0)}/apply": "<label>Email <input></label><input type=file aria-label=Resume>",
        }
    )
    world.user.replies = {"Did you submit": "yes"}
    assert launch_app(["--next"]) == 0
    assert len(world.user.asked) == 1  # only the check at the end
    assert world.ai_calls == ["read", "tailor"]
    assert world.resumes() == 1
    assert statuses(world) == [JobStatus.APPLIED]
    [form] = [tab for tab in page.context.pages if "lever" in tab.url]
    assert form.locator("input[type=file]").evaluate("f => f.files.length") == 1


def test_several_forms_are_filled_side_by_side(
    world: World, site: Callable[..., Page], capsys: pytest.CaptureFixture[str]
) -> None:
    found(world, "AI Engineer", "AI Engineer", "AI Engineer", "AI Engineer")
    launch_app(["--prepare"])
    form = "<label>Email <input></label><label>Favourite tool <input id=tool></label>"
    pages = {f"{lever(number)}/apply": form for number in range(3)}
    pages[f"{lever(3)}/apply"] = "<p>Not found</p>"
    pages["https://jobs.lever.co/thanks"] = "<p>Thank you for applying</p>"
    context = site({"https://start.example.com/again": "<p>Start</p>"} | pages).context
    tabs: dict[str, Page] = {}

    def submit_two(first: Page) -> str | None:
        """The user sends the second and the first, and leaves the third."""
        if not tabs:
            assert first in context.pages
            tabs.update({tab.url: tab for tab in context.pages})
        for number in (1, 0):
            tab = tabs[f"{lever(number)}/apply"]
            if tab.url.endswith("/apply"):
                assert tab.locator("input").first.input_value() == "asha@example.com"
                tab.locator("#tool").fill(f"Tool {number}")
                for _ in range(3):
                    world.notice()
                tab.goto("https://jobs.lever.co/thanks")
                return None
        tabs[f"{lever(2)}/apply"].locator("#tool").fill("Tool 2")
        for _ in range(3):
            world.notice()
        return ""

    world.user.replies = {
        "each in its own tab": submit_two,
        "Did you submit the application to": "no",
    }
    assert launch_app(["--next"]) == 0
    assert statuses(world) == [
        JobStatus.APPLIED,
        JobStatus.APPLIED,
        JobStatus.AWAITING_REVIEW,
        JobStatus.FAILED,
    ]
    output = capsys.readouterr().out
    assert output.count("Sent: ") == 2
    assert "may be closed" in output
    for company in range(4):  # equally good ones come in the order in which they were found
        assert re.search(rf"^[1-4]\. AI Engineer, Acme {company}", output, re.MULTILINE)
    assert "4 jobs" in output
    with closing(open_database(world.data_dir / DATABASE_NAME)) as conn:
        saved = conn.execute("SELECT answer FROM qa_memory").fetchall()
    assert [row["answer"] for row in saved] == ["Tool 2"]  # one question, its latest answer


def test_forms_are_filled_one_by_one_if_the_user_wants_that(
    world: World, site: Callable[..., Page], capsys: pytest.CaptureFixture[str]
) -> None:
    config = Config(job_titles=["AI Engineer"], forms_at_once=1)
    save_settings(world.data_dir / "config.json", config)
    found(world, "AI Engineer", "AI Engineer")
    launch_app(["--prepare"])
    pages = {lever(n): job_data(title="AI Engineer") for n in range(2)}
    pages |= {f"{lever(n)}/apply": "<label>Email <input></label>" for n in range(2)}
    site({"https://start.example.com/again": "<p>Start</p>"} | pages)
    world.user.replies = {"Did you submit this": "yes"}
    assert launch_app(["--next"]) == 0
    assert len(world.user.asked) == 2
    assert "Filling in all" not in capsys.readouterr().out
    assert statuses(world) == [JobStatus.APPLIED] * 2


def test_a_job_can_be_turned_down_at_the_end(world: World, site: Callable[..., Page]) -> None:
    found(world, "AI Engineer")
    launch_app(["--prepare"])
    form = {f"{lever(0)}/apply": "<label>Email <input></label>"}
    start = {"https://start.example.com/again": "<p>Start</p>"}
    site(start | {lever(0): job_data(title="AI Engineer")} | form)
    world.user.replies = {"Did you submit": "unwanted"}
    assert launch_app(["--next"]) == 0
    assert statuses(world) == [JobStatus.SKIPPED_BY_USER]


def test_a_job_that_closed_meanwhile_is_not_applied_to(
    world: World, site: Callable[..., Page], capsys: pytest.CaptureFixture[str]
) -> None:
    found(world, "AI Engineer")
    launch_app(["--prepare"])
    site({lever(0): "<p>This job is no longer available.</p>"})
    world.user.replies = {"resume for this job is ready": "yes"}
    launch_app(["--next"])
    assert statuses(world) == [JobStatus.FAILED]
    assert "Did you submit" not in " ".join(world.user.asked)


@pytest.mark.usefixtures("no_visits")
def test_a_changed_resume_makes_the_prepared_ones_old(world: World) -> None:
    found(world, "AI Engineer")
    launch_app(["--prepare"])
    later = time.time() + 60
    os.utime(world.data_dir / "base_resumes" / "main.json", (later, later))
    launch_app(["--prepare"])
    assert world.resumes() == 2


def test_portal_jobs_are_read_on_their_site(
    world: World, site: Callable[..., Page], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(prepare_commands, "PAUSE_MS", 0)
    links = [f"https://www.naukri.com/job-listings-{number}" for number in range(3)]
    titles = ["AI Engineer", "Senior AI Engineer", "AI Engineer"]
    pages = {
        link: job_data(title=title, hiringOrganization={"name": f"Firm {number}"})
        for number, (link, title) in enumerate(zip(links, titles, strict=True))
    }
    pages[links[2]] = "<p>Nothing to see</p>"
    with closing(open_database(world.data_dir / DATABASE_NAME)) as conn:
        for number, link in enumerate(links):
            JobStore(conn).record(
                JobPosting(portal="naukri", url=link, title="AI Engineer", company=f"Firm {number}")
            )
    site(pages)
    assert launch_app(["--prepare"]) == 0
    assert statuses(world) == [JobStatus.READY, JobStatus.READY, JobStatus.FAILED]
    assert world.user.asked == []


@pytest.mark.parametrize("page", ["<title>Just a moment</title>", "<input type=password>"])
def test_a_site_that_refuses_is_left_alone(
    world: World,
    site: Callable[..., Page],
    monkeypatch: pytest.MonkeyPatch,
    page: str,
) -> None:
    monkeypatch.setattr("job_copilot.automation.assistant.CHECK_WAIT_SECONDS", 0)
    link = "https://www.naukri.com/job-listings-1"
    with closing(open_database(world.data_dir / DATABASE_NAME)) as conn:
        JobStore(conn).record(JobPosting(portal="naukri", url=link, title="AI Engineer"))
    site({link: page})
    assert launch_app(["--prepare"]) == 1
    assert statuses(world) == [JobStatus.DISCOVERED]
    assert world.user.asked == []  # nobody may be there to answer


@pytest.mark.usefixtures("no_visits")
def test_a_missing_login_stops_only_that_site(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    world.logged_in = False
    link = "https://www.naukri.com/job-listings-1"
    with closing(open_database(world.data_dir / DATABASE_NAME)) as conn:
        JobStore(conn).record(JobPosting(portal="naukri", url=link, title="AI Engineer"))
    found(world, "AI Engineer")
    assert launch_app(["--prepare"]) == 1
    assert "--login naukri" in capsys.readouterr().out
    assert statuses(world) == [JobStatus.DISCOVERED, JobStatus.READY]
    assert world.resumes() == 1


@pytest.mark.usefixtures("no_visits")
def test_problems_with_the_ai(
    world: World, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    found(world, "AI Engineer", "AI Engineer, Chat")
    errors: list[Exception | None] = [InvalidAnswerError("No valid answer."), None]

    def sometimes(*_: object) -> Resume:
        if error := errors.pop(0):
            raise error
        return RESUME

    monkeypatch.setattr(prepare_commands, "tailor", sometimes)
    assert launch_app(["--prepare"]) == 0
    assert "1 job(s) are checked" in capsys.readouterr().out

    def spent(*_: object) -> object:
        raise DailyBudgetReachedError("Daily limit reached.")

    monkeypatch.setattr(prepare_commands, "tailor", spent)
    assert launch_app(["--prepare"]) == 1
    assert "Daily limit reached." in capsys.readouterr().out


def test_unconfirmed_points_come_first(
    world: World, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    path = world.data_dir / "base_resumes" / "main.json"
    path.write_text(
        path.read_text(encoding="utf-8").replace('"confirmed":true', '"confirmed":false', 1),
        encoding="utf-8",
    )
    assert launch_app(["--prepare"]) == 1
    assert "--confirm-points" in capsys.readouterr().out


PORTAL_JOB = "https://www.linkedin.com/jobs/view/123/"
COMPANY_JOB = "https://careers.acme.example/jobs/7"
_LEAVE = "https://www.linkedin.com/safety/go/?url=https%3A%2F%2Fcareers.acme.example%2Fjobs%2F7"


def pass_on(world: World, site: Callable[..., Page], company: str | None) -> Page:
    """A job on LinkedIn whose Apply button leads to the company's own page."""
    with closing(open_database(world.data_dir / DATABASE_NAME)) as conn:
        JobStore(conn).record(
            JobPosting(portal="linkedin", url=PORTAL_JOB, title="AI Engineer", company="Acme")
        )
    pages = {
        PORTAL_JOB: "<title>AI Engineer | Acme | LinkedIn</title><p>About the job</p>"
        f"<p>We look for people with Python.</p><p>Similar jobs</p><a href='{_LEAVE}'>Apply</a>"
    }
    return site(pages | ({COMPANY_JOB: company} if company else {}))


@pytest.mark.parametrize(
    ("company", "status", "told"),
    [
        (f"<main>{WORK}</main>", "SKIPPED_FILTER", "Needs 5+ years"),
        ("<h1>This job is no longer available.</h1>", "FAILED", "This job is closed"),
        (f"<main>{WORK.replace('5+ years', 'Some')}</main>", "READY", ""),
        ("<h1>Welcome to Acme</h1>", "READY", ""),
        (None, "READY", ""),
    ],
)
def test_the_companys_own_page_decides(
    world: World,
    site: Callable[..., Page],
    monkeypatch: pytest.MonkeyPatch,
    company: str | None,
    status: str,
    told: str,
) -> None:
    def read(text: str) -> Requirements:
        world.ai_calls.append(text)
        needs = Experience(min_years=5, quote="5+ years") if "5+ years" in text else Experience()
        return Requirements(experience=needs, required_skills=[AnyOfSkills(any_of=["Python"])])

    monkeypatch.setattr(prepare_commands, "JobReader", lambda _: read)
    page = pass_on(world, site, company)
    assert prepare_commands.check_jobs() == 0
    job = world.job()
    assert job["status"] == status
    assert told in (job["reason_detail"] or "")
    assert len(world.ai_calls) == (status != "FAILED")  # both texts are paid for only once
    assert world.resumes() == 0
    if status == "READY":
        is_read = company is not None and "main" in company
        assert ("Checked with the description on careers.acme.example." in job["notes"]) is is_read
        assert ("only the portal's text was checked" in job["notes"]) is not is_read
    assert page.context.pages == [page.context.pages[0], page]


def let_hours_pass(world: World, hours: int = 7) -> None:
    before = utc_text(datetime.now(UTC) - timedelta(hours=hours))
    with closing(open_database(world.data_dir / DATABASE_NAME)) as conn:
        conn.execute("UPDATE job_sources SET seen_at = ?", (before,))


def mark_started(world: World) -> None:
    with closing(open_database(world.data_dir / DATABASE_NAME)) as conn:
        JobStore(conn).set_status(1, JobStatus.AWAITING_REVIEW)


@pytest.mark.parametrize("is_started", [False, True])
def test_a_job_that_was_suitable_is_looked_at_again_and_left_out_once_closed(
    world: World,
    site: Callable[..., Page],
    capsys: pytest.CaptureFixture[str],
    is_started: bool,
) -> None:
    pass_on(world, site, f"<main>{WORK.replace('5+ years', 'Some')}</main>")
    assert prepare_commands.check_jobs() == 0
    assert world.job()["status"] == "READY"
    if is_started:
        mark_started(world)
    closed = f"<title>AI Engineer | Acme | LinkedIn</title>No longer accepting applications{WORK}"
    site({PORTAL_JOB: closed})
    assert prepare_commands.check_jobs() == 0
    assert "closed" not in capsys.readouterr().out  # seen a moment ago, so it is not opened again

    let_hours_pass(world)
    assert prepare_commands.check_jobs() == 0
    assert "This job is closed." in capsys.readouterr().out
    assert world.job()["status"] == ("AWAITING_REVIEW" if is_started else "FAILED")
    assert (CLOSED_MEANWHILE in (world.job()["notes"] or "")) is is_started
    assert world.ai_calls == ["read"]


def test_a_job_that_is_still_open_stays(
    world: World, site: Callable[..., Page], monkeypatch: pytest.MonkeyPatch
) -> None:
    pass_on(world, site, None)
    assert prepare_commands.check_jobs() == 0
    let_hours_pass(world)
    assert prepare_commands.check_jobs() == 0
    assert world.job()["status"] == "READY"
    assert world.ai_calls == ["read"]
    monkeypatch.setattr(prepare_commands, "open_page", lambda *_: pytest.fail("opened again"))
    assert prepare_commands.check_jobs() == 0


@pytest.mark.parametrize("other_is_open", [False, True])
def test_a_job_with_two_links_is_closed_only_if_both_are(
    world: World, site: Callable[..., Page], other_is_open: bool
) -> None:
    page = pass_on(world, site, None)
    assert prepare_commands.check_jobs() == 0
    second = "https://www.linkedin.com/jobs/view/456/"
    with closing(open_database(world.data_dir / DATABASE_NAME)) as conn:
        JobStore(conn).record(
            JobPosting(portal="linkedin", url=second, title="AI Engineer", company="Acme")
        )
        conn.execute("UPDATE job_sources SET job_id = 1")
        conn.execute("DELETE FROM job_events WHERE job_id != 1")
        conn.execute("DELETE FROM jobs WHERE id != 1")
    let_hours_pass(world)
    gone = "<p>No longer accepting applications</p>"
    is_open = "<title>AI Engineer | Acme | LinkedIn</title><p>About the job</p><p>Python.</p>"
    site({PORTAL_JOB: gone, second: is_open if other_is_open else gone})
    assert prepare_commands.check_jobs() == 0
    assert world.job()["status"] == ("READY" if other_is_open else "FAILED")
    assert page.context.pages


def test_a_job_that_fails_at_first_sight_needs_no_second_page(
    world: World, site: Callable[..., Page], monkeypatch: pytest.MonkeyPatch
) -> None:
    config = Config(job_titles=["AI Engineer"], excluded_keywords=["Python"])
    save_settings(world.data_dir / "config.json", config)
    pass_on(world, site, None)
    monkeypatch.setattr(prepare_commands, "read_company_text", lambda *_: pytest.fail("opened"))
    assert prepare_commands.check_jobs() == 0
    assert world.job()["reason_code"] == "EXCLUDED_KEYWORD"
    assert world.ai_calls == []


def test_a_search_goes_on_with_reading_the_descriptions(
    world: World, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def search(_: str) -> int:
        found(world, "AI Engineer", "AI Engineer, Chat")
        return 0

    monkeypatch.setattr(prepare_commands, "find_jobs", search)
    assert prepare_commands.find_and_check() == 0
    assert statuses(world) == ["READY", "READY"]
    assert world.ai_calls == ["read", "read"]
    assert "2 job(s) suit you, by what their descriptions ask for." in capsys.readouterr().out
