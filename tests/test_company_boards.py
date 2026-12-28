"""Career pages of watched companies, with made-up answers of the four job boards."""

import contextlib
import json
from contextlib import closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx2
import pytest
from pydantic import ValidationError

from job_copilot import search_commands
from job_copilot.core.company_boards import (
    SUGGESTIONS,
    Board,
    BoardError,
    Opening,
    board_from_link,
    find_boards,
    is_complete,
    is_open_to_india,
    read_board,
    read_description,
)
from job_copilot.core.database import DATABASE_NAME, open_database
from job_copilot.core.jobs import JobPosting, JobStore
from job_copilot.core.settings import Config, Profile, save_settings
from job_copilot.main import launch_app

NOW = datetime.now(UTC)
FRESH = (NOW - timedelta(days=5)).isoformat()
GREENHOUSE = "https://job-boards.greenhouse.io/acme"
TEXT = "&lt;p&gt;Build agents.&lt;/p&gt;&lt;p&gt;Python&lt;/p&gt;"


def greenhouse_job(number: int, title: str, place: str, published: str = FRESH) -> dict[str, Any]:
    return {
        "id": number,
        "title": title,
        "company_name": "Acme Careers",
        "location": {"name": place},
        "first_published": published,
        "absolute_url": f"https://acme.example/jobs?gh_jid={number}",
    }


class Boards:
    """Answers like the job boards. Everything that is not in `pages` does not exist."""

    def __init__(self, pages: dict[str, Any]) -> None:
        self.pages = pages
        self.asked: list[str] = []

    def client(self) -> httpx2.Client:
        return httpx2.Client(transport=httpx2.MockTransport(self._answer))

    def _answer(self, request: httpx2.Request) -> httpx2.Response:
        address = str(request.url).split("?")[0]
        self.asked.append(address)
        if address not in self.pages:
            return httpx2.Response(404)
        return httpx2.Response(200, text=json.dumps(self.pages[address]))


@pytest.mark.parametrize(
    ("link", "board"),
    [
        (GREENHOUSE, Board("greenhouse", "acme")),
        ("https://boards.greenhouse.io/acme/jobs/123", Board("greenhouse", "acme")),
        (
            "https://boards.greenhouse.io/embed/job_app?for=acme&token=1",
            Board("greenhouse", "acme"),
        ),
        ("https://jobs.lever.co/acme/0c1d/apply", Board("lever", "acme")),
        ("https://jobs.eu.lever.co/acme", Board("lever", "acme", in_europe=True)),
        ("https://jobs.ashbyhq.com/Acme%20AI/x", Board("ashby", "Acme AI")),
        ("https://careers.smartrecruiters.com/Acme", Board("smartrecruiters", "Acme")),
        ("https://boards.greenhouse.io/embed/job_board", None),
        ("https://acme.example/careers", None),
        ("https://www.linkedin.com/company/acme", None),
        ("Acme", None),
    ],
)
def test_links_lead_to_the_list_of_a_company(link: str, board: Board | None) -> None:
    assert board_from_link(link) == board
    if board:
        assert board_from_link(board.link) == board


def test_every_suggestion_can_be_watched() -> None:
    assert Config(watched_companies=list(SUGGESTIONS)).watched_companies == list(SUGGESTIONS)
    with pytest.raises(ValidationError, match="acme.example"):
        Config(watched_companies=["https://acme.example/careers"])


@pytest.mark.parametrize(
    ("place", "is_open"),
    [
        ("Bengaluru, India", True),
        ("In-office in Bangalore", True),
        ("Gurgaon", True),
        ("Remote - India", True),
        ("New York; Pune", True),
        ("Remote", True),
        ("Hybrid / Remote", True),
        ("Remote - APAC", True),
        ("", True),
        ("Remote - US", False),
        ("Remote, Canada", False),
        ("London, UK", False),
        ("Indianapolis, Indiana", False),
    ],
)
def test_places_that_somebody_in_india_can_work_from(place: str, *, is_open: bool) -> None:
    assert is_open_to_india(place) is is_open


def test_greenhouse_openings_get_a_link_to_their_form() -> None:
    api = "https://boards-api.greenhouse.io/v1/boards/acme/jobs"
    job = greenhouse_job(12, "AI Engineer", "Pune, India")
    boards = Boards({api: {"jobs": [job]}, f"{api}/12": {"content": TEXT}})
    board = Board("greenhouse", "acme")
    with boards.client() as http:
        (opening,) = read_board(board, http)
        assert opening.posting.url == "https://boards.greenhouse.io/embed/job_app?for=acme&token=12"
        assert (opening.posting.company, opening.posting.title) == ("Acme", "AI Engineer")
        assert opening.published_at == datetime.fromisoformat(FRESH)
        # The age limit of the portals must not see the date of a company's own site.
        assert opening.posting.posted_at is None
        assert read_description(board, opening, http) == "Build agents.\nPython"


def test_lever_and_ashby_openings_have_their_text() -> None:
    lever = {
        "id": "0c1d",
        "text": "Data Analyst",
        "hostedUrl": "https://jobs.lever.co/acme-labs/0c1d",
        "createdAt": int(NOW.timestamp() * 1000),
        "country": "IN",
        "workplaceType": "hybrid",
        "categories": {"location": "multiple", "allLocations": ["multiple", "Pune"]},
        "description": "<p>About us</p>",
        "lists": [{"text": "You need", "content": "<li>SQL</li><li>Python</li>"}],
        "additional": "<p>Benefits</p>",
    }
    ashby = {
        "id": "77",
        "title": "ML Engineer",
        "jobUrl": "https://jobs.ashbyhq.com/acme/77",
        "publishedAt": FRESH,
        "location": "Bengaluru",
        "secondaryLocations": [{"location": "Mumbai"}],
        "isRemote": True,
        "workplaceType": None,
        "descriptionHtml": "<p>Train models.</p>",
    }
    boards = Boards(
        {
            "https://api.lever.co/v0/postings/acme-labs": [lever],
            "https://api.ashbyhq.com/posting-api/job-board/acme": {"jobs": [ashby]},
        }
    )
    with boards.client() as http:
        (first,) = read_board(Board("lever", "acme-labs"), http)
        (second,) = read_board(Board("ashby", "acme"), http)
    assert (first.posting.company, first.posting.location) == ("Acme Labs", "Pune; India")
    assert first.posting.work_mode == "Hybrid"
    assert first.description == "About us\n\nYou need\nSQL\nPython\n\nBenefits"
    assert (second.posting.location, second.posting.work_mode) == ("Bengaluru; Mumbai", "Remote")
    assert second.description == "Train models."


def test_smartrecruiters_is_asked_for_india_page_by_page() -> None:
    api = "https://api.smartrecruiters.com/v1/companies/Acme/postings"
    place = {"city": "Pune", "country": "in", "remote": False, "hybrid": True}
    job = {
        "id": "744",
        "name": "Python Developer",
        "company": {"name": "Acme Inc"},
        "location": place,
        "releasedDate": FRESH,
    }
    sections = {
        "jobDescription": {"title": "Job Description", "text": "<p>Write APIs.</p>"},
        "videos": {"urls": []},
        "qualifications": {"title": "Qualifications", "text": "<li>Python</li>"},
    }
    boards = Boards(
        {api: {"content": [job] * 100}, f"{api}/744": {"jobAd": {"sections": sections}}}
    )
    board = Board("smartrecruiters", "Acme")
    with boards.client() as http:
        openings = read_board(board, http)
        assert len(openings) == 500  # and no further, however many there are
        posting = openings[0].posting
        assert posting.url == "https://jobs.smartrecruiters.com/Acme/744"
        assert (posting.location, posting.work_mode) == ("Pune, India", "Hybrid")
        text = read_description(board, openings[0], http)
    assert text == "Job Description\nWrite APIs.\n\nQualifications\nPython"


def test_a_company_is_found_by_its_name() -> None:
    jobs = [greenhouse_job(1, "AI Engineer", "Pune"), greenhouse_job(2, "Clerk", "Remote - US")]
    boards = Boards({"https://boards-api.greenhouse.io/v1/boards/acmelabs/jobs": {"jobs": jobs}})
    with boards.client() as http:
        (found,) = find_boards(" Acme Labs ", http)
        assert (found.company, found.open, found.in_india) == ("Acme", 2, 1)
        assert found.link == "https://job-boards.greenhouse.io/acmelabs"
        with pytest.raises(BoardError, match="No openings were found"):
            find_boards("Nobody", http)
        with pytest.raises(BoardError, match="Try only the name"):
            find_boards("https://acme.example/careers", http)


@pytest.fixture
def boards(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Boards:
    monkeypatch.setenv("JOB_COPILOT_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(search_commands, "BOARD_PAUSE_SECONDS", 0)
    config = Config(
        job_titles=["AI Engineer"],
        preferred_locations=["Pune"],
        posted_within_hours=24,
        excluded_keywords=["night shift"],
        fresher_mode=True,
        watched_companies=[GREENHOUSE, "https://jobs.lever.co/gone"],
    )
    save_settings(tmp_path / "config.json", config)
    save_settings(tmp_path / "profile.json", Profile(skills=["Python"]))
    open_database(tmp_path / DATABASE_NAME).close()
    old = (NOW - timedelta(days=60)).isoformat()
    jobs = [
        greenhouse_job(1, "AI Engineer", "Pune"),
        greenhouse_job(2, "Senior AI Engineer", "Pune"),
        greenhouse_job(3, "AI Engineer, Search", "Remote - US"),
        greenhouse_job(4, "AI Engineer, Ads", "Pune", old),
        greenhouse_job(5, "AI Engineer, Support", "Pune"),
    ]
    api = "https://boards-api.greenhouse.io/v1/boards/acme/jobs"
    pages = Boards(
        {
            api: {"jobs": jobs},
            f"{api}/1": {"content": TEXT},
            f"{api}/5": {"content": "<p>Night shift</p>"},
        }
    )
    client = pages.client()
    monkeypatch.setattr(httpx2, "Client", lambda: contextlib.nullcontext(client))
    return pages


def test_the_search_reads_the_watched_companies(
    boards: Boards, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # One company is gone, which is said but stops nothing.
    assert launch_app(["--search", "companies"]) == 1
    output = capsys.readouterr().out
    assert "Acme: 5 open, 1 new and suitable" in output
    assert "gone: This company has no list" in output
    for reason in ("SENIORITY_TAG", "LOCATION_MISMATCH", "TOO_OLD", "EXCLUDED_KEYWORD"):
        assert f"1 {reason}" in output
    # The text of jobs that were already ruled out was not even asked for.
    assert [address.rsplit("/", 1)[-1] for address in boards.asked] == ["jobs", "1", "5", "gone"]

    with closing(open_database(tmp_path / DATABASE_NAME)) as conn:
        (job,) = conn.execute("SELECT * FROM jobs").fetchall()
        assert (job["title"], job["jd_text"]) == ("AI Engineer", "Build agents.\nPython")
        # It stays in the list for longer than a job of a portal would.
        conn.execute("UPDATE jobs SET created_at = '2026-01-01T00:00:00+00:00'")
        oldest = {"naukri": NOW - timedelta(hours=24)}
        assert len(JobStore(conn).waiting("hash", oldest)) == 1
        conn.execute("UPDATE job_sources SET portal = 'naukri'")
        assert JobStore(conn).waiting("hash", oldest) == []
        assert len(JobStore(conn).waiting("hash", {"unstop": NOW})) == 1


def test_the_second_search_finds_nothing_new(
    boards: Boards, capsys: pytest.CaptureFixture[str]
) -> None:
    launch_app(["--search", "companies"])
    capsys.readouterr()
    boards.asked.clear()
    launch_app(["--search", "companies"])
    assert "Acme: 5 open, 0 new" in capsys.readouterr().out
    assert not any(address.endswith("/1") for address in boards.asked)  # its text is known


def test_a_job_that_is_no_longer_listed_is_dropped(
    boards: Boards, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    launch_app(["--search", "companies"])
    api = "https://boards-api.greenhouse.io/v1/boards/acme/jobs"
    with closing(open_database(tmp_path / DATABASE_NAME)) as conn:
        store = JobStore(conn)
        other = JobPosting(
            portal="greenhouse",
            url="https://boards.greenhouse.io/embed/job_app?for=acmelabs&token=900",
            title="AI Engineer",
            company="Acme Labs",
        )
        store.record(other)
        boards.pages[api] = {"jobs": []}
        launch_app(["--search", "companies"])
        assert (
            "acme: no open, 0 new and suitable at first sight, 1 closed" in capsys.readouterr().out
        )
        rows = conn.execute("SELECT company, status, reason_detail FROM jobs ORDER BY id")
        assert [tuple(row) for row in rows] == [
            ("Acme", "FAILED", "The company no longer lists this job."),
            ("Acme Labs", "DISCOVERED", None),
        ]


@pytest.mark.parametrize("link", SUGGESTIONS[:2] + SUGGESTIONS[10:12] + SUGGESTIONS[-2:])
def test_job_links_start_alike(link: str) -> None:
    board = board_from_link(link)
    assert board is not None
    assert board_from_link(f"{board.job_links_start}1") == board


def test_a_list_that_was_cut_off_is_not_complete() -> None:
    posting = JobPosting(portal="smartrecruiters", url="https://jobs.smartrecruiters.com/acme/1")
    board = board_from_link("https://careers.smartrecruiters.com/acme")
    assert board is not None
    assert is_complete(board, [Opening(posting, None)] * 499)
    assert not is_complete(board, [Opening(posting, None)] * 500)


def test_without_companies_there_is_nothing_to_look_at(
    boards: Boards, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    save_settings(tmp_path / "config.json", Config(job_titles=["AI Engineer"]))
    assert launch_app(["--search", "companies"]) == 1
    assert "Add companies to watch" in capsys.readouterr().out
    assert boards.asked == []
