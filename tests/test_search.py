"""Search on made-up result pages, then going through the jobs that were found."""

import html
import json
import re
from collections.abc import Callable
from contextlib import closing
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zlib import crc32

import pytest
from playwright.sync_api import BrowserContext, Page

from job_copilot import browser_commands, prepare_commands, search_commands
from job_copilot.ai.client import InvalidAnswerError
from job_copilot.automation import assistant, job_search
from job_copilot.automation.assistant import RunState, open_page
from job_copilot.automation.job_page import JobPage, read_job
from job_copilot.automation.job_search import SEARCH_PAGES, read_results
from job_copilot.core.database import DATABASE_NAME, open_database
from job_copilot.core.jobs import JobStatus
from job_copilot.core.requirements import AnyOfSkills, Requirements
from job_copilot.core.settings import Config, Profile, save_settings
from job_copilot.main import launch_app
from tests.test_job_page import job_data
from tests.world import World

TODAY = date.today()
NOW = datetime.now(UTC)
CONFIG = Config(
    job_titles=["AI Engineer"],
    preferred_locations=["Pune"],
    enabled_portals=["linkedin", "naukri"],
    posted_within_hours=24,
    fresher_mode=True,
)
PROFILE = Profile(years_experience=1, skills=["Python"])


def linkedin_card(number: int, title: str, place: str, posted: str) -> str:
    key = f"componentkey='job-card-component-ref-{number}'"
    return (
        f"<div role=button {key}><div {key}><p><span>{title} (Verified job)</span>"
        f"<span aria-hidden=true>{title}</span></p><p>Acme</p><p>{place}</p>"
        f"<p>3 ago people work here</p><p><span>Posted {posted}</span>"
        f"<span aria-hidden=true>{posted}</span></p><p>Easy Apply</p></div></div>"
    )


def naukri_card(number: int, title: str, place: str, posted: str) -> str:
    link = f"https://www.naukri.com/job-listings-{number}"
    return (
        f"<div class=srp-jobtuple-wrapper><a class='title ' href='{link}'>{title}</a>"
        f"<a class=' comp-name '>Beta</a><span class=locWdth>{place}</span>"
        f"<span class='job-post-day '>{posted}</span></div>"
    )


def hirist_card(number: int, title: str, place: str, posted: str) -> str:
    return (
        f"<div class='x joblist-card-v2'><a href='/j/some-job-{number}?ref=sp&jobPos=1'>"
        f"<p data-testid=job_title>{title}<span class=save-icon><svg><title>Save</title></svg>"
        f"</span></p><span data-testid=job_experience>0 - 1 yrs</span>"
        f"<p data-testid=job_location>{place}</p><span data-testid=date_posted_mobile>x</span>"
        f"<span data-testid=date_posted>Posted {posted}</span></a></div>"
    )


def instahyre_card(number: int, shown: str, slug: str, place: str = "Pune") -> str:
    return (
        f"<a id=employer-profile-opportunity href='/job-{number}-{slug}/'>"
        f"<h2 class=company-name> {shown} </h2>"
        f"<span class='chip chip-location'><img>{place}</span></a>"
    )


def cutshort_job(title: str, posted: datetime = NOW, **changes: Any) -> dict[str, Any]:
    slug = re.sub(r"[^A-Za-z0-9]+", "-", title)
    return {
        "publicUrl": f"https://cutshort.io/job/{slug}-Acme-{crc32(title.encode()):08x}",
        "headline": title,
        "locations": ["Pune"],
        "remoteType": "remote_not_okay",
        "companyId": {"name": "Acme"},
        "expRange": {"min": 0, "max": 2},
        "jobFactSummary": {"postedDate": posted.isoformat().replace("+00:00", "Z")},
    } | changes


def cutshort_page(*jobs: dict[str, Any]) -> str:
    cards = [f"<h2><a href='{job['publicUrl']}'>{job['headline']}</a></h2>" for job in jobs]
    state = {"state": {"data": {"data": {"pageData": {"jobs": jobs}}}}}
    data = {"props": {"pageProps": {"dehydratedState": {"queries": [state]}}}}
    script = f"<script id=__NEXT_DATA__ type='application/json'>{json.dumps(data)}</script>"
    return "".join(cards) + "<h2><a href='/job/not-in-the-data-aaaaaaaa'>Other</a></h2>" + script


def indeed_page(*jobs: dict[str, Any]) -> str:
    cards = "".join(f"<a data-jk={job['jobkey']} href=/rc/clk>{job['title']}</a>" for job in jobs)
    model = {"metaData": {"mosaicProviderJobCardsModel": {"results": jobs}}}
    data = json.dumps({"providerData": {"mosaic-provider-jobcards": model}})
    return f"<script>window.mosaic={data}</script>{cards}<a data-jk=0000000000000000>Ad</a>"


def address(portal: str, title: str = "AI Engineer") -> str:
    return SEARCH_PAGES[portal].address(title, CONFIG, PROFILE)


@pytest.fixture
def search(world: World, monkeypatch: pytest.MonkeyPatch) -> World:
    save_settings(world.data_dir / "config.json", CONFIG)
    save_settings(world.data_dir / "profile.json", PROFILE)
    monkeypatch.setattr(search_commands, "PAUSE_MS", 0)
    monkeypatch.setattr(prepare_commands, "PAUSE_MS", 0)
    monkeypatch.setattr(job_search, "RESULTS_WAIT_MS", 300)
    return world


def unstop_card(number: int, title: str, place: str, years: str, posted: str) -> str:
    return (
        f"<a class='item opp_{number}' href='/jobs/some-job-{number}'><h3> {title} </h3>"
        f"<p>Acme</p><div><span>{years}</span></div><div><span> Full Time </span></div>"
        f"<div><span class='single-wrap job_location'> {place}</span></div>"
        f"<label> Posted {posted} </label><label> 11 days left </label></a>"
    )


def ycombinator_page(*jobs: dict[str, Any]) -> str:
    data = html.escape(json.dumps({"props": {"jobPostings": jobs}}))
    links = "".join(f"<a href='{job['url']}'>{job['title']}</a><a>Apply</a>" for job in jobs)
    return f"<div data-page='{data}'>{links}</div>"


def jobs(world: World) -> dict[str, str]:
    with closing(open_database(world.data_dir / DATABASE_NAME)) as conn:
        return {row["title"]: row["status"] for row in conn.execute("SELECT * FROM jobs")}


def test_the_addresses_ask_for_new_jobs_only() -> None:
    assert "keywords=AI%20Engineer" in address("linkedin")
    assert "f_TPR=r86400" in address("linkedin")
    assert address("naukri") == (
        "https://www.naukri.com/ai-engineer-jobs?k=ai%20engineer&experience=1&jobAge=1"
    )
    # Hirist can only be asked for the last 3 days. Its cards show the rest.
    assert address("hirist") == (
        "https://www.hirist.com/search/ai-engineer"
        "?query=ai-engineer&minexp=0&maxexp=1&posting=3&page=0"
    )
    assert address("indeed") == (
        "https://in.indeed.com/jobs?q=AI+Engineer&l=India&fromage=1&sort=date"
    )
    assert address("ycombinator") == "https://www.ycombinator.com/jobs/location/india"
    # Cutshort asks programs not to use its text search. This page has the jobs of every title.
    assert address("cutshort") == "https://cutshort.io/jobs/startup-jobs"
    assert address("instahyre").endswith(
        "&skills=AI%20Engineer&years=1&location=Pune%2CWork%20From%20Home"
    )


def test_cards_are_read(site: Callable[..., Page]) -> None:
    page = site(
        {address("linkedin"): linkedin_card(7, "AI Engineer", "Pune (Hybrid)", "1 day ago")}
    )
    [job] = read_results(page, "linkedin", NOW)
    assert job.url == "https://www.linkedin.com/jobs/view/7/"
    assert (job.title, job.company, job.location) == ("AI Engineer", "Acme", "Pune")
    assert job.work_mode == "Hybrid"
    assert job.posted_at == NOW - timedelta(hours=24)

    cards = naukri_card(8, "ML Engineer", "Hybrid - Pune, Mumbai", "Few hours ago")
    [job] = read_results(site({address("naukri"): cards}), "naukri", NOW)
    assert job.url == "https://www.naukri.com/job-listings-8"
    assert (job.title, job.company, job.location) == ("ML Engineer", "Beta", "Pune, Mumbai")
    assert (job.work_mode, job.posted_at) == ("Hybrid", NOW)

    cards = hirist_card(5, "Acme - AI Engineer", "Pune/Others", "today")
    cards += hirist_card(6, "ML Engineer", "Remote", "2 days ago")
    first, second = read_results(site({address("hirist"): cards}), "hirist", NOW)
    assert first.url == "https://www.hirist.com/j/some-job-5"
    assert (first.title, first.company, first.location) == ("Acme - AI Engineer", "", "Pune")
    assert first.posted_at == NOW
    assert second.work_mode == "Remote"
    assert second.posted_at is not None
    assert second.posted_at.astimezone().date() == TODAY - timedelta(days=2)

    cards = instahyre_card(1, "Acme - AI Engineer - Vision", "ai-engineer-vision-at-acme-pune")
    cards += instahyre_card(2, "A - B - AI Engineer", "ai-engineer-at-a-b-pune", "Work From Home")
    cards += instahyre_card(3, "AI Engineer", "unlike-at-acme-pune")
    found = read_results(site({address("instahyre"): cards}), "instahyre", NOW)
    assert [(job.company, job.title) for job in found] == [
        ("Acme", "AI Engineer - Vision"),
        ("A - B", "AI Engineer"),
        ("", "AI Engineer"),
    ]
    assert found[0].url == "https://www.instahyre.com/job-1-ai-engineer-vision-at-acme-pune/"
    assert [job.work_mode for job in found] == [None, "Remote", None]
    assert {job.posted_at for job in found} == {None}


def test_cutshort_jobs_are_read_from_the_data_in_its_page(site: Callable[..., Page]) -> None:
    posted = datetime(2026, 12, 25, 7, 57, 15, tzinfo=UTC)
    found = [
        cutshort_job("AI Engineer A", posted, locations=["Chennai", "Pune"], expRange={"min": 1}),
        cutshort_job("AI Engineer B", locations=[], remoteType="remote_only", expRange=None),
        cutshort_job("AI Engineer C", remoteType="remote_okay"),
    ]
    page = site({address("cutshort"): cutshort_page(*found)})
    first, second, third = read_results(page, "cutshort", NOW)
    assert first.url == found[0]["publicUrl"]
    assert (first.title, first.company, first.location) == (
        "AI Engineer A",
        "Acme",
        "Chennai, Pune",
    )
    assert (first.work_mode, first.posted_at, first.min_years) == (None, posted, 1)
    assert (second.work_mode, second.location, second.min_years) == ("Remote", "Remote", None)
    assert (third.work_mode, third.location) == ("Remote", "Pune")


def test_indeed_jobs_are_read_with_their_exact_time(site: Callable[..., Page]) -> None:
    posted = datetime(2026, 12, 26, 17, 0, 9, 835000, tzinfo=UTC)
    common = {"company": "Acme", "createDate": int(posted.timestamp() * 1000)}
    found: list[dict[str, Any]] = [
        {
            "jobkey": "a8e233114fad765e",
            "title": "AI Engineer A",
            "formattedLocation": "Remote",
            "remoteWorkModel": {"type": "REMOTE_ALWAYS"},
        },
        {
            "jobkey": "b8e233114fad765e",
            "title": "AI Engineer B",
            "formattedLocation": "Pune, Maharashtra",
            "remoteWorkModel": {"type": "REMOTE_HYBRID"},
        },
        {
            "jobkey": "c8e233114fad765e",
            "title": "AI Engineer C",
            "formattedLocation": "Pune, Maharashtra",
        },
    ]
    page = site({address("indeed"): indeed_page(*(job | common for job in found))})
    first, second, third = read_results(page, "indeed", NOW)
    assert first.url == "https://in.indeed.com/viewjob?jk=a8e233114fad765e"
    assert (first.title, first.company, first.posted_at) == ("AI Engineer A", "Acme", posted)
    assert (first.location, first.work_mode) == ("Remote", "Remote")
    assert (second.location, second.work_mode) == ("Pune, Maharashtra", "Hybrid")
    assert (third.location, third.work_mode) == ("Pune, Maharashtra", None)


@pytest.mark.parametrize(
    ("title", "wanted"),
    [
        ("GenAI Engineer", "roles=machine-learning-engineering"),
        ("Artificial Intelligence Engineer", "roles=machine-learning-engineering"),
        ("Data Science", "roles=data-science"),
        ("Data Analyst", "roles=data-analysis"),
        ("MERN Developer", "roles=full-stack-development"),
        ("Python Developer", "roles=backend-development"),
        ("SDE", "roles=software-development"),
        ("Maintenance Technician", "searchTerm=Maintenance+Technician"),
    ],
)
def test_unstop_is_asked_for_the_role_that_fits_a_title(title: str, wanted: str) -> None:
    link = SEARCH_PAGES["unstop"].address(title, CONFIG, PROFILE)
    assert link.startswith("https://unstop.com/job?")
    assert wanted in link


def test_unstop_jobs_are_read_with_the_day_they_were_posted(site: Callable[..., Page]) -> None:
    cards = (
        unstop_card(
            1,
            "AI Engineer",
            "In Office | Pune, Mumbai",
            "<b>1 -</b><b> 4 </b> years",
            "Dec 24, 2026",
        ),
        unstop_card(
            2, "ML Engineer", "Work from Home", "No prior experience required", "Dec 23, 2026"
        ),
        unstop_card(3, "Data Analyst", "Hybrid | Pune", "<b>2 </b> years", "soon"),
    )
    page = site({address("unstop"): "".join(cards)})
    first, second, third = read_results(page, "unstop", NOW)
    assert first.url == "https://unstop.com/jobs/some-job-1"
    assert (first.title, first.company, first.location) == ("AI Engineer", "Acme", "Pune, Mumbai")
    assert (first.work_mode, first.min_years) == ("Onsite", 1)
    assert first.posted_at is not None
    # Only the day is known, so it counts as posted when that day ended.
    assert first.posted_at.astimezone().strftime("%Y-%m-%d %H:%M") == "2026-12-24 23:59"
    assert (second.work_mode, second.location, second.min_years) == ("Remote", "Remote", None)
    assert (third.work_mode, third.location, third.min_years) == ("Hybrid", "Pune", 2)
    assert third.posted_at is None


def test_ycombinator_jobs_are_read_from_the_data_in_its_page(site: Callable[..., Page]) -> None:
    common = {"companyName": "Acme", "createdAt": "11 days", "minExperience": "Any (new grads ok)"}
    found = [
        common
        | {"title": "AI Engineer ", "url": "/companies/acme/jobs/a8q0HAf-ai", "location": "IN"},
        common
        | {
            "title": "ML Engineer",
            "url": "/companies/acme/jobs/b8q0HAf-ml",
            "location": "Bengaluru, KA, IN / Remote (IN)",
            "createdAt": "about 1 month",
            "minExperience": "5+ years",
        },
    ]
    page = site({address("ycombinator"): ycombinator_page(*found)})
    first, second = read_results(page, "ycombinator", NOW)
    assert first.url == "https://www.ycombinator.com/companies/acme/jobs/a8q0HAf-ai"
    assert (first.title, first.company, first.location) == ("AI Engineer", "Acme", "India")
    assert (first.posted_at, first.min_years) == (NOW - timedelta(days=11), None)
    assert (second.work_mode, second.min_years) == ("Remote", 5)
    assert "Bengaluru" in (second.location or "")
    assert second.posted_at == NOW - timedelta(days=30)


def test_titles_that_share_a_page_need_one_visit(
    search: World, site: Callable[..., Page], monkeypatch: pytest.MonkeyPatch
) -> None:
    config = CONFIG.model_copy(
        update={"job_titles": ["AI Engineer", "ML Engineer", "GenAI Engineer", "Data Analyst"]}
    )
    save_settings(search.data_dir / "config.json", config)
    day = f"{date.today():%b %d, %Y}"
    pages = {
        SEARCH_PAGES["unstop"].address(title, config, PROFILE): unstop_card(
            number, title, "In Office | Pune", "", day
        )
        for number, title in enumerate(("ML Engineer", "Data Analyst"))
    }
    site(pages)
    visited = []

    def count_and_open(context: BrowserContext, link: str) -> RunState | None:
        visited.append(link)
        return open_page(context, link)

    monkeypatch.setattr(search_commands, "open_page", count_and_open)
    search.logged_in = False  # visitors can search too
    assert launch_app(["--search", "unstop"]) == 0
    assert visited == list(pages)
    assert set(jobs(search)) == {"ML Engineer", "Data Analyst"}


def test_a_site_with_its_own_limit_keeps_older_jobs(
    search: World, site: Callable[..., Page], capsys: pytest.CaptureFixture[str]
) -> None:
    config = CONFIG.model_copy(update={"job_titles": ["AI Engineer"]})
    address = SEARCH_PAGES["unstop"].address("AI Engineer", config, PROFILE)
    # Unstop shows only the day, and the end of it counts: this job is 24 to 48 hours old.
    day = f"{date.today() - timedelta(days=2):%b %d, %Y}"
    site({address: unstop_card(1, "AI Engineer", "In Office | Pune", "", day)})
    path = search.data_dir / "config.json"
    save_settings(path, config)
    assert launch_app(["--search", "unstop"]) == 0
    assert "1 TOO_OLD" in capsys.readouterr().out

    save_settings(path, config.model_copy(update={"posted_within_hours_by_site": {"unstop": 48}}))
    assert launch_app(["--search", "unstop"]) == 0
    assert "1 job(s) waiting" in capsys.readouterr().out


def test_cutshort_needs_one_visit_for_all_titles(
    search: World,
    site: Callable[..., Page],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    config = CONFIG.model_copy(update={"job_titles": ["AI Engineer", "Data Analyst"]})
    save_settings(search.data_dir / "config.json", config)
    old = NOW - timedelta(hours=30)
    found = [
        cutshort_job("AI Engineer"),
        cutshort_job("Data Analyst", expRange={"min": 1, "max": 3}),
        cutshort_job("Data Analyst, Sales", expRange={"min": 2, "max": 4}),
        cutshort_job("AI Engineer, Vision", old),
    ]
    site({address("cutshort"): cutshort_page(*found)})
    visited = []

    def count_and_open(context: BrowserContext, link: str) -> RunState | None:
        visited.append(link)
        return open_page(context, link)

    monkeypatch.setattr(search_commands, "open_page", count_and_open)
    search.logged_in = False  # visitors can search too
    assert launch_app(["--search", "cutshort"]) == 0
    assert visited == [address("cutshort")]
    assert set(jobs(search)) == {"AI Engineer", "Data Analyst"}
    output = capsys.readouterr().out
    assert "1 EXPERIENCE_MISMATCH" in output
    assert "1 TOO_OLD" in output
    assert "newest job" not in output

    # The site can show a list that it made the day before.
    site({address("cutshort"): cutshort_page(cutshort_job("AI Engineer, Vision", old))})
    assert launch_app(["--search", "cutshort"]) == 0
    assert f"newest job in it is from {old.astimezone():%d %b, %H:%M}" in capsys.readouterr().out


def test_a_site_set_aside_is_searched_only_when_named(
    search: World, capsys: pytest.CaptureFixture[str]
) -> None:
    config = CONFIG.model_copy(update={"enabled_portals": ["cutshort"]})
    save_settings(search.data_dir / "config.json", config)
    assert launch_app(["--search"]) == 0
    assert "Searching" not in capsys.readouterr().out
    assert launch_app(["--search", "monster"]) == 1
    assert "cutshort" not in capsys.readouterr().out


def test_the_user_can_do_a_check_for_robots_in_the_window(
    search: World,
    site: Callable[..., Page],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(assistant, "CHECK_WAIT_SECONDS", 0)
    monkeypatch.setattr(browser_commands, "FREE_SECONDS", 0)
    job = {
        "jobkey": "a8e233114fad765e",
        "title": "AI Engineer",
        "company": "Acme",
        "formattedLocation": "Pune, Maharashtra",
        "createDate": int(NOW.timestamp() * 1000),
    }
    check = "<title>Just a moment...</title>"
    site({address("indeed"): check})
    search.user.replies = {"checking for robots": "stop"}
    assert launch_app(["--search", "indeed"]) == 1
    assert "Try again much later" in capsys.readouterr().out
    assert jobs(search) == {}

    # Going on without having done it changes nothing.
    search.user.replies = {"checking for robots": "continue"}
    assert launch_app(["--search", "indeed"]) == 1

    def do_the_check(page: Page) -> None:
        assert search.notice() is None
        page.set_content(indeed_page(job))
        # Nobody has to say that it is done.

    search.user.replies = {"checking for robots": do_the_check}
    assert launch_app(["--search", "indeed"]) == 0
    assert jobs(search) == {"AI Engineer": JobStatus.DISCOVERED}


def test_only_suitable_new_jobs_are_kept(
    search: World, site: Callable[..., Page], capsys: pytest.CaptureFixture[str]
) -> None:
    cards = [
        linkedin_card(1, "AI Engineer", "Pune (On-site)", "5 hours ago"),
        linkedin_card(2, "Senior AI Engineer", "Pune", "5 hours ago"),
        linkedin_card(3, "AI Engineer, Vision", "Kochi (On-site)", "5 hours ago"),
        linkedin_card(4, "AI Engineer, Speech", "Kochi (Remote)", "5 hours ago"),
        linkedin_card(5, "AI Engineer, Search", "Pune", "1 day ago"),
        linkedin_card(6, "Plumber", "Pune", "1 hour ago"),
    ]
    # Naukri says "1 day ago" for everything posted yesterday.
    more = naukri_card(9, "Python AI Developer", "Pune", "1 day ago")
    more += naukri_card(10, "AI Developer, Chat", "Pune", "2 days ago")
    site({address("linkedin"): "".join(cards), address("naukri"): more})
    assert launch_app(["--search"]) == 0
    assert set(jobs(search)) == {"AI Engineer", "AI Engineer, Speech", "Python AI Developer"}
    output = capsys.readouterr().out
    assert output.count("1 TOO_OLD") == 2
    assert "3 job(s) waiting" in output
    assert search.ai_calls == []

    assert launch_app(["--search", "linkedin"]) == 0
    assert "0 new" in capsys.readouterr().out
    assert len(jobs(search)) == 3


def test_each_run_continues_with_other_titles(
    search: World, site: Callable[..., Page], capsys: pytest.CaptureFixture[str]
) -> None:
    config = CONFIG.model_copy(
        update={"job_titles": ["AI Engineer", "AI Developer", "Data Analyst"]}
    )
    save_settings(
        search.data_dir / "config.json", config.model_copy(update={"max_searches_per_run": 1})
    )
    site({address("naukri", title): "" for title in ("AI Engineer", "Data Analyst")})
    for title in ("AI Engineer", "Data Analyst", "AI Engineer"):  # "AI Developer" means the same
        assert launch_app(["--search", "naukri"]) == 0
        assert f"  {title}: no results" in capsys.readouterr().out


def test_search_stops_at_a_robot_check(
    search: World, site: Callable[..., Page], capsys: pytest.CaptureFixture[str]
) -> None:
    site({address("naukri"): "<title>Access denied</title>"})
    assert launch_app(["--search", "naukri"]) == 1
    assert "much later" in capsys.readouterr().out


def test_search_needs_a_login_and_a_known_portal(
    search: World, capsys: pytest.CaptureFixture[str]
) -> None:
    search.logged_in = False
    assert launch_app(["--search", "naukri"]) == 1
    assert "--login naukri" in capsys.readouterr().out
    assert launch_app(["--search", "wellfound"]) == 1
    assert "linkedin, naukri" in capsys.readouterr().out


def found_on_naukri(site: Callable[..., Page], *titles: str) -> None:
    cards = [naukri_card(n, title, "Pune", "Today") for n, title in enumerate(titles)]
    pages = {address("naukri"): "".join(cards)}
    for number, title in enumerate(titles):
        data = job_data(title=title, datePosted=TODAY.isoformat())
        pages[f"https://www.naukri.com/job-listings-{number}"] = data
    site(pages)
    assert launch_app(["--search", "naukri"]) == 0


def test_the_list_is_worked_through_with_the_users_consent(
    search: World, site: Callable[..., Page]
) -> None:
    found_on_naukri(site, "AI Engineer", "AI Engineer, Vision", "AI Engineer, Speech")
    answers = iter(["no", "yes", "stop"])
    search.user.replies = {
        "Make a resume": lambda _: next(answers),
        "Did you submit": "yes",
        "next job": "yes",
    }
    assert launch_app(["--next"]) == 1
    assert list(jobs(search).values()) == [
        JobStatus.SKIPPED_BY_USER,
        JobStatus.APPLIED,
        JobStatus.READY,
    ]
    assert search.ai_calls.count("tailor") == 1


def test_the_best_match_is_offered_first(
    search: World, site: Callable[..., Page], capsys: pytest.CaptureFixture[str]
) -> None:
    found_on_naukri(site, "AI Engineer, Vision and Speech", "AI Engineer")
    assert "about" in capsys.readouterr().out
    search.user.replies = {"Make a resume": "stop"}
    assert launch_app(["--next"]) == 1
    status = jobs(search)
    assert status["AI Engineer"] == JobStatus.READY
    assert status["AI Engineer, Vision and Speech"] == JobStatus.DISCOVERED
    assert "Match: " in capsys.readouterr().out


def test_a_job_the_ai_cannot_read_does_not_stop_the_round(
    search: World,
    site: Callable[..., Page],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    found_on_naukri(site, "AI Engineer", "AI Engineer, Vision")
    replies = iter([None, Requirements(required_skills=[AnyOfSkills(any_of=["Python"])])])

    def read(_: str) -> Requirements:
        if (reply := next(replies)) is None:
            raise InvalidAnswerError("No valid answer.")
        return reply

    monkeypatch.setattr(prepare_commands, "JobReader", lambda _: read)
    search.user.replies = {"Make a resume": "no"}
    assert launch_app(["--next"]) == 0
    assert "No valid answer." in capsys.readouterr().out
    assert list(jobs(search).values()) == [JobStatus.FAILED, JobStatus.SKIPPED_BY_USER]


def test_hirist_from_search_to_the_users_own_apply(
    search: World, site: Callable[..., Page], capsys: pytest.CaptureFixture[str]
) -> None:
    link = "https://www.hirist.com/j/some-job-5"
    posted = f"{TODAY:%d-%m-%Y}"
    elsewhere = "https://www.naukri.com/job-listings-0"
    found_on_naukri(site, "AI Engineer")
    search.user.replies = {"Make a resume": "no"}
    save_settings(search.data_dir / "config.json", CONFIG)
    assert launch_app(["--next"]) == 0

    config = CONFIG.model_copy(update={"enabled_portals": ["hirist"]})
    save_settings(search.data_dir / "config.json", config)
    cards = hirist_card(5, "Beta - AI Engineer", "Pune", "today")
    cards += hirist_card(6, "Beta - AI Engineer, Chat", "Pune", "today")
    beta = {"datePosted": posted, "hiringOrganization": {"name": "Beta"}}
    same = job_data(title="Beta - AI Engineer", **beta)
    chat = job_data(title="Beta - AI Engineer, Chat", **beta)
    site({address("hirist"): cards, link: same, link.replace("-5", "-6"): chat, elsewhere: ""})
    assert launch_app(["--search"]) == 0
    search.user.asked.clear()
    search.user.replies = {"Make a resume": "yes", "Did you submit": "yes", "next job": "yes"}
    assert launch_app(["--next"]) == 0
    # The first is the one from Naukri that the user did not want.
    assert "You skipped this job earlier." in capsys.readouterr().out
    assert jobs(search) == {
        "AI Engineer": JobStatus.SKIPPED_BY_USER,
        "AI Engineer, Chat": JobStatus.APPLIED,
    }
    assert any("Hirist can send" in question for question in search.user.asked)
    assert not any("answers are needed" in question for question in search.user.asked)


def test_instahyre_dates_are_found_by_opening_a_few_jobs(
    search: World,
    site: Callable[..., Page],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    config = CONFIG.model_copy(update={"job_titles": ["AI Engineer", "Data Analyst"]})
    save_settings(search.data_dir / "config.json", config)
    names = {number: f"AI Engineer {chr(64 + number)}" for number in range(1, 21)}
    links = {n: f"https://www.instahyre.com/job-{n}-x-at-acme-pune/" for n in range(1, 31)}
    cards = [instahyre_card(n, f"Acme - {name}", "x-at-acme-pune") for n, name in names.items()]
    cards.append(instahyre_card(30, "Acme - Plumber", "x-at-acme-pune"))
    # The second search finds two of them again, and newer ones that need not be opened.
    more = [
        instahyre_card(n, f"Acme - Data Analyst {n}", "x-at-acme-pune") for n in (3, 15, 21, 22)
    ]
    pages = {
        address("instahyre"): "".join(cards),
        address("instahyre", "Data Analyst"): "".join(more),
    }
    for n, link in links.items():
        day = TODAY if n > 17 else TODAY - timedelta(days=30 - n)
        pages[link] = job_data(datePosted=day.isoformat())
    pages[links[19]] = "This job has expired"
    site(pages)
    opened = []

    def count_and_read(page: Page, link: str) -> JobPage:
        opened.append(link)
        return read_job(page, link)

    monkeypatch.setattr(search_commands, "read_job", count_and_read)
    search.logged_in = False  # visitors can search too
    assert launch_app(["--search", "instahyre"]) == 0
    assert len(opened) <= 6
    expected = {names[18], names[19], names[20], "Data Analyst 21", "Data Analyst 22"}
    assert set(jobs(search)) == expected
    output = capsys.readouterr().out
    assert "17 TOO_OLD" in output
    assert "1 TITLE_MISMATCH" in output


def test_unsuitable_and_closed_jobs_are_passed_over(
    search: World, site: Callable[..., Page], capsys: pytest.CaptureFixture[str]
) -> None:
    found_on_naukri(site, "AI Engineer", "AI Engineer, Vision", "AI Engineer, Speech")
    site(
        {
            "https://www.naukri.com/job-listings-0": "This job has expired",
        }
    )
    save_settings(
        search.data_dir / "config.json", CONFIG.model_copy(update={"excluded_keywords": ["agents"]})
    )
    assert launch_app(["--next"]) == 0
    assert list(jobs(search).values()) == [
        JobStatus.FAILED,
        JobStatus.SKIPPED_FILTER,
        JobStatus.SKIPPED_FILTER,
    ]
    assert search.user.asked == []
    assert launch_app(["--next"]) == 0
    assert "--search" in capsys.readouterr().out


def test_the_list_stops_at_the_daily_limit(
    search: World, site: Callable[..., Page], capsys: pytest.CaptureFixture[str]
) -> None:
    save_settings(
        search.data_dir / "config.json",
        CONFIG.model_copy(update={"max_applications_per_day_by_site": {"naukri": 1}}),
    )
    found_on_naukri(site, "AI Engineer", "AI Engineer, Vision")
    search.user.replies = {"Make a resume": "yes", "Did you submit": "yes", "next job": "yes"}
    assert launch_app(["--next"]) == 0
    assert launch_app(["--next"]) == 0
    assert "tomorrow" in capsys.readouterr().out
    assert list(jobs(search).values()) == [JobStatus.APPLIED, JobStatus.DISCOVERED]


def test_priority_links_come_first_and_are_asked_about_once(
    search: World, site: Callable[..., Page], capsys: pytest.CaptureFixture[str]
) -> None:
    found_on_naukri(site, "AI Engineer")
    links = ["https://jobs.lever.co/acme/1", "https://jobs.lever.co/acme/2"]
    site({links[0]: job_data(title="AI Engineer, Chosen"), links[1]: job_data(title="Plumber")})
    save_settings(
        search.data_dir / "config.json",
        CONFIG.model_copy(update={"priority_urls": ["not a link", *links]}),
    )
    search.user.replies = {"Make a resume": "yes", "Did you submit": "yes", "next job": "yes"}
    assert launch_app(["--next"]) == 0
    assert "Not a web address" in capsys.readouterr().out
    # The user chose these, so an unsuitable one is offered before it is skipped.
    assert sum("Apply anyway" in question for question in search.user.asked) == 1
    assert jobs(search) == {
        "AI Engineer": JobStatus.APPLIED,
        "AI Engineer, Chosen": JobStatus.APPLIED,
        "Plumber": JobStatus.SKIPPED_FILTER,
    }
    search.user.asked.clear()
    assert launch_app(["--next"]) == 0
    assert search.user.asked == []
