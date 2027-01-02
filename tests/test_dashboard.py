"""The dashboard's server: who may use it, what it does, and the page in a real browser."""

import json
import re
import socket
import threading
import time
import webbrowser
from collections.abc import Iterator
from contextlib import closing
from datetime import UTC, datetime, timedelta
from datetime import time as clock
from pathlib import Path
from queue import Queue
from types import SimpleNamespace
from typing import Any

import httpx2
import pytest
import uvicorn
from fastapi.testclient import TestClient
from playwright.sync_api import Browser, Page, Route, expect

from job_copilot.ai.client import load_ai_settings
from job_copilot.console import ask_user, say
from job_copilot.core import health
from job_copilot.core.ai_models import AiTask, load_choices
from job_copilot.core.answers import AnswerBook
from job_copilot.core.background import Background, load_background
from job_copilot.core.company_boards import BoardError, FoundBoard
from job_copilot.core.database import DATABASE_NAME, open_database
from job_copilot.core.documents import (
    CoverLetter,
    InterviewQuestion,
    InterviewSheet,
    SkillProof,
    load_document,
    save_document,
)
from job_copilot.core.job_url import PORTAL_DOMAINS, SET_ASIDE
from job_copilot.core.jobs import JobPosting, JobStatus, JobStore
from job_copilot.core.requirements import AnyOfSkills, Experience, Requirements
from job_copilot.core.resume import load_resume
from job_copilot.core.resume_versions import PointVersions, Versions, load_versions, save_versions
from job_copilot.core.settings import Config, Profile, filter_hash, load_settings, save_settings
from job_copilot.core.site_login import AccountState, SiteAccounts, load_site_login
from job_copilot.core.skills import Relation, SkillLink, SkillLinks
from job_copilot.core.verifier import JobVerifier
from job_copilot.ui import api, server
from job_copilot.ui.runs import Runner
from job_copilot.ui.server import create_app
from tests.resume_data import RESUME
from tests.test_answers import CONTACT, PROFILE

SITE = "http://127.0.0.1"
ATTACK = "<img src=x onerror='window.hacked = 1'><script>window.hacked = 1</script>"


@pytest.fixture
def data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("JOB_COPILOT_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("GMAIL_APP_PASSWORD", raising=False)
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.setattr(api, "scheduled_time", lambda: None)
    draft = RESUME.model_copy(deep=True, update={"contact": CONTACT})
    draft.experience[0].confirmed = False
    (tmp_path / "base_resumes").mkdir()
    (tmp_path / "base_resumes" / "main.json").write_text(draft.model_dump_json(), encoding="utf-8")
    save_settings(tmp_path / "config.json", Config(job_titles=["AI Engineer"]))
    save_settings(tmp_path / "profile.json", PROFILE)
    with closing(open_database(tmp_path / DATABASE_NAME)) as conn:
        store = JobStore(conn)
        for number, title in enumerate(["AI Engineer", "=cmd()", ATTACK], start=1):
            url = f"https://www.linkedin.com/jobs/view/{number}/"
            store.record(JobPosting(portal="linkedin", url=url, title=title, company="Acme"))
        store.set_status(2, JobStatus.AWAITING_REVIEW)
        conn.execute("UPDATE jobs SET jd_text = ? WHERE id = 3", (ATTACK,))
    return tmp_path


@pytest.fixture
def client(data_dir: Path) -> TestClient:
    client = TestClient(create_app("launch"), base_url=SITE, headers={"Origin": SITE})
    assert client.get("/", params={"token": "launch"}).status_code == 200
    return client


def runner(client: TestClient) -> Runner:
    found: Runner = client.app.state.runner  # type: ignore[attr-defined]
    return found


def test_only_the_window_that_was_opened_gets_in(data_dir: Path) -> None:
    app = create_app("launch")
    stranger = TestClient(app, base_url=SITE, headers={"Origin": SITE})
    assert stranger.get("/").status_code == 401
    assert stranger.get("/", params={"token": "guess"}).status_code == 401
    assert stranger.get("/api/overview").status_code == 401
    assert stranger.post("/api/run", json={"task": "search"}).status_code == 401
    assert stranger.get("/static/app.js").status_code == 401

    opened = TestClient(app, base_url=SITE)
    first = opened.get("/", params={"token": "launch"}, follow_redirects=False)
    assert first.headers["location"] == "/"
    cookie = first.headers["set-cookie"].lower()
    assert "httponly" in cookie
    assert "samesite=strict" in cookie
    assert opened.get("/api/overview").status_code == 200
    # The link in the browser's history is worthless afterwards.
    assert stranger.get("/", params={"token": "launch"}).status_code == 401


@pytest.mark.parametrize("origin", ["http://evil.example", "http://127.0.0.1:9999", "null", ""])
def test_other_pages_cannot_press_buttons(client: TestClient, origin: str) -> None:
    response = client.post("/api/run", json={"task": "search"}, headers={"Origin": origin})
    assert response.status_code == 403
    assert runner(client).snapshot()["state"] == "IDLE"


def test_nothing_foreign_may_load(client: TestClient) -> None:
    headers = client.get("/").headers
    assert "default-src 'self'" in headers["content-security-policy"]
    assert "unsafe" not in headers["content-security-policy"]
    assert headers["cache-control"] == "no-store"
    assert client.get("/docs").status_code == 404


def test_companies_to_watch_are_looked_up_and_saved(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    link = "https://jobs.lever.co/acme"
    assert "https://jobs.lever.co/meesho" in client.get("/api/companies").json()
    monkeypatch.setattr(api, "find_boards", lambda *_: [FoundBoard(link, "Acme", 9, 4)])
    found = client.post("/api/companies/find", json={"text": "acme"}).json()
    assert found == [{"link": link, "company": "Acme", "open": 9, "in_india": 4}]

    def nothing(*_: object) -> list[FoundBoard]:
        raise BoardError("No openings were found.")

    monkeypatch.setattr(api, "find_boards", nothing)
    answer = client.post("/api/companies/find", json={"text": "acme"})
    assert (answer.status_code, answer.json()["detail"]) == (422, "No openings were found.")

    config = client.get("/api/config").json()
    saved = client.put("/api/config", json=config | {"watched_companies": [link]})
    assert saved.json()["watched_companies"] == [link]
    wrong = client.put("/api/config", json=config | {"watched_companies": ["https://acme.com"]})
    assert wrong.status_code == 422


def test_the_daily_search_is_turned_on_and_off(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    chosen: list[clock | None] = [None]
    monkeypatch.setattr(api, "scheduled_time", lambda: chosen[-1])
    monkeypatch.setattr(api, "schedule", chosen.append)
    monkeypatch.setattr(api, "unschedule", lambda: chosen.append(None))
    assert client.get("/api/daily").json() == {"time": None, "last": None}
    assert client.put("/api/daily", json={"time": "08:30"}).json()["time"] == "08:30"
    assert chosen[-1] == clock(8, 30)
    assert client.put("/api/daily", json={"time": "late"}).status_code == 422
    assert client.put("/api/daily", json={"time": None}).json()["time"] is None


def test_answers_and_reminders(client: TestClient, data_dir: Path) -> None:
    client.post("/api/jobs/2/decision", json={"decision": "applied"})
    assert client.get("/api/replies").json() == {"latest": [], "silent": []}
    with closing(open_database(data_dir / DATABASE_NAME)) as conn:
        long_ago = (datetime.now(UTC) - timedelta(days=9)).isoformat(timespec="seconds")
        conn.execute("UPDATE job_events SET created_at = ? WHERE job_id = 2", (long_ago,))
    [silent] = client.get("/api/replies").json()["silent"]
    assert silent["job_id"] == 2

    written = client.post("/api/jobs/2/reminder", json={"decision": "draft"}).json()
    assert not written["in_gmail"]
    assert Path(written["path"]).is_relative_to(data_dir)
    assert client.get("/api/replies").json()["silent"] == []
    assert client.post("/api/jobs/1/reminder", json={"decision": "draft"}).status_code == 422

    job = client.post("/api/jobs/2/standing", json={"kind": "INTERVIEW"}).json()
    assert job["standing"] == "INTERVIEW"
    applied = client.get("/api/jobs", params={"view": "applied"}).json()["jobs"]
    assert applied[0]["standing"] == "INTERVIEW"
    assert client.get("/api/replies").json()["latest"][0]["job_id"] == 2
    assert client.delete(f"/api/replies/{job['replies'][0]['id']}").json()["latest"] == []
    assert client.delete("/api/replies/99").status_code == 404
    assert client.post("/api/jobs/2/standing", json={"kind": "HIRED"}).status_code == 422


def test_answers_are_shown_and_corrected_on_the_page(
    address: tuple[str, Runner], browser: Browser, data_dir: Path
) -> None:
    url, _ = address
    with closing(open_database(data_dir / DATABASE_NAME)) as conn:
        JobStore(conn).set_status(2, JobStatus.APPLIED)
        long_ago = (datetime.now(UTC) - timedelta(days=9)).isoformat(timespec="seconds")
        conn.execute("UPDATE job_events SET created_at = ? WHERE job_id = 2", (long_ago,))
    page = browser.new_page()
    page.goto(f"{url}/?token=launch")
    expect(page.get_by_role("heading", name="Ask for news?")).to_be_visible()
    page.get_by_role("button", name="Write a reminder").click()
    expect(page.locator("#toast")).to_contain_text("It is saved as")
    expect(page.get_by_role("heading", name="Ask for news?")).to_be_hidden()

    page.goto(f"{url}/#jobs/applied")
    page.get_by_label("I heard from them:").select_option("INTERVIEW")
    expect(page.locator(".detail .badge", has_text="Interview")).to_be_visible()
    expect(page.locator(".list")).to_contain_text("Interview")
    page.get_by_role("button", name="Remove").click()
    expect(page.locator(".detail")).to_contain_text("None found so far.")
    page.close()


def test_costs_of_a_month(client: TestClient) -> None:
    found = client.get("/api/costs").json()
    assert found["total"] == 0 and found["daily_limit"] == 1 and len(found["months"]) == 1
    assert len(client.get("/api/costs?month=2026-02").json()["days"]) == 28
    assert client.get("/api/costs?month=2026-13").status_code == 422


def test_insights_are_empty_at_first_and_then_count(client: TestClient) -> None:
    found = client.get("/api/insights").json()
    assert found["total"]["found"] == 3
    assert found["total"]["applied"] == 0
    client.post("/api/jobs/2/decision", json={"decision": "applied"})
    client.post("/api/jobs/2/standing", json={"kind": "TEST"})
    total = client.get("/api/insights").json()["total"]
    assert (total["applied"], total["answered"], total["good"]) == (1, 1, 1)


def test_a_letter_can_be_changed_and_forgotten(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("job_copilot.document_commands.build_letter_pdf", lambda *_: b"%PDF-1.4")
    assert client.get("/api/jobs/1").json()["letter"] is None
    assert client.get("/api/jobs/1/letter.pdf").status_code == 404
    changed = client.put("/api/jobs/1/letter", json={"text": "Dear team, hello."}).json()
    assert changed["letter"]["text"] == "Dear team, hello.\n"
    assert client.get("/api/jobs/1/letter.pdf").content == b"%PDF-1.4"
    assert client.delete("/api/jobs/1/letter").json()["letter"] is None
    assert client.put("/api/jobs/99/letter", json={"text": "x"}).status_code == 404


def test_the_job_that_was_clicked_stays_open(address: tuple[str, Runner], browser: Browser) -> None:
    """The first job of a list is opened by itself, and its answer can come after the click."""
    url, _ = address
    page = browser.new_page()
    held: list[Route] = []
    page.goto(f"{url}/?token=launch")
    page.route(re.compile(r"/api/jobs/(?!3$)\d+$"), lambda route: held.append(route))
    page.goto(f"{url}/#jobs/unchecked")
    page.get_by_role("button", name="onerror").click()
    expect(page.locator(".detail h2").first).to_contain_text("onerror")
    assert held
    for route in held:
        route.continue_()
    page.wait_for_timeout(500)
    expect(page.locator(".detail h2").first).to_contain_text("onerror")
    page.close()


def test_letter_and_interview_sheet_on_the_page(
    address: tuple[str, Runner], browser: Browser, data_dir: Path
) -> None:
    url, _ = address
    sheet = InterviewSheet(
        introduction="I build things.",
        skills=[
            SkillProof(skill="Python", points=["Acme: Cleaned data."]),
            SkillProof(skill="Go", points=[]),
        ],
        questions=[InterviewQuestion(question=f"Why {ATTACK}?", points=[])],
        to_ask=["What comes next?"],
    )
    with closing(open_database(data_dir / DATABASE_NAME)) as conn:
        save_document(conn, 3, sheet)
        save_document(conn, 3, CoverLetter(text="Dear team,\n\nhello.\n"))
    page = browser.new_page()
    page.goto(f"{url}/?token=launch")
    page.goto(f"{url}/#jobs/unchecked")
    page.get_by_role("button", name="onerror").click()
    page.get_by_text("Interview sheet").click()
    expect(page.locator(".sheet")).to_contain_text(f"Why {ATTACK}?")
    expect(page.locator(".sheet")).to_contain_text("Not in your resume.")
    assert page.evaluate("window.hacked") is None
    page.get_by_text("Cover letter", exact=True).click()
    page.get_by_label("Cover letter").fill("Changed")
    page.get_by_role("button", name="Save", exact=True).click()
    expect(page.locator("#toast")).to_contain_text("Saved.")
    with closing(open_database(data_dir / DATABASE_NAME)) as conn:
        assert load_document(conn, 3, CoverLetter) == CoverLetter(text="Changed\n")
    page.close()


def test_a_site_set_aside_is_not_listed(client: TestClient) -> None:
    listed = {portal["key"] for portal in client.get("/api/overview").json()["portals"]}
    assert "hirist" in listed
    assert "cutshort" not in listed


def test_secrets_are_never_returned(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GMAIL_APP_PASSWORD", "abcdefghijklmnop")
    monkeypatch.setenv("GROQ_API_KEY", "gsk-secret")
    response = client.get("/api/overview")
    assert (response.json()["gmail"], response.json()["ai_ready"]) == (True, True)
    assert "abcdefgh" not in response.text
    assert "gsk-secret" not in response.text


def wait_for(client: TestClient, state: str) -> dict[str, Any]:
    for _ in range(100):
        snapshot: dict[str, Any] = client.get("/api/run").json()
        if snapshot["state"] == state:
            return snapshot
        time.sleep(0.02)
    raise AssertionError(f"never became {state}: {snapshot}")


def test_a_run_asks_its_questions_on_the_page(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    answers: list[str] = []

    def work() -> int:
        say("\nAI Engineer, Acme")
        say("PROCEED")
        say("\nPAUSED_REVIEW\n  filled in: Email")
        answers.append(ask_user(None, "\nApply?", ("yes", "no")))
        answers.append(ask_user(None, "Press Apply."))
        say("Not logged in. Run: job-copilot --login naukri")
        return 0

    monkeypatch.setattr(api, "apply_to_next", work)
    assert client.post("/api/run", json={"task": "next"}).status_code == 200
    asked = wait_for(client, "WAITING")
    assert asked["question"]["choices"] == ["yes", "no"]
    assert asked["question"]["text"] == "Apply?"
    assert "This job suits you." in asked["lines"]
    assert not any("PAUSED" in line for line in asked["lines"])
    # One run at a time.
    assert client.post("/api/run", json={"task": "search"}).status_code == 409

    number = asked["question"]["id"]
    wrong = client.post("/api/run/answer", json={"question": number, "answer": "maybe"})
    assert wrong.status_code == 409
    client.post("/api/run/answer", json={"question": number, "answer": "yes"})
    late = client.post("/api/run/answer", json={"question": number, "answer": "no"})
    assert late.status_code == 409

    client.post("/api/run/answer", json={"question": wait_for(client, "WAITING")["question"]["id"]})
    ended = wait_for(client, "IDLE")
    assert answers == ["yes", ""]
    # The page has buttons where the terminal has commands.
    assert ended["lines"][-1] == "Not logged in. Log in to naukri on the Accounts page."
    assert client.get("/api/run", params={"after": ended["next"]}).json()["lines"] == []


def test_a_question_can_answer_itself(client: TestClient) -> None:
    answers: list[str] = []
    seen = threading.Event()

    def work() -> int:
        answers.append(ask_user(None, "Sent?", (), lambda: "sent" if seen.is_set() else None))
        answers.append(ask_user(None, "Next?", ("yes", "no")))
        return 0

    runner(client).start("next", work)
    first = wait_for(client, "WAITING")["question"]
    assert first["text"] == "Sent?"
    seen.set()
    deadline = time.monotonic() + 5
    while (second := client.get("/api/run").json()["question"]) in (None, first):
        assert time.monotonic() < deadline
        time.sleep(0.05)
    assert second["text"] == "Next?"
    # An answer to the first question comes too late.
    late = client.post("/api/run/answer", json={"question": first["id"]})
    assert late.status_code == 409
    client.post("/api/run/answer", json={"question": second["id"], "answer": "no"})
    wait_for(client, "IDLE")
    assert answers == ["sent", "no"]


def test_a_run_can_be_stopped_and_a_crash_is_reported(client: TestClient) -> None:
    def endless() -> int:
        ask_user(None, "Wait?")
        raise AssertionError("must not go on")

    runner(client).start("next", endless)
    wait_for(client, "WAITING")
    client.post("/api/run/stop")
    assert "Stopped." in wait_for(client, "IDLE")["lines"][-1]

    def crash() -> int:
        raise RuntimeError("secret detail")

    runner(client).start("next", crash)
    lines = wait_for(client, "IDLE")["lines"]
    assert "Something went wrong" in lines[-1]
    assert "secret detail" not in "".join(lines)


def test_a_run_needs_a_real_link_or_site(client: TestClient) -> None:
    for start in ({"task": "apply", "target": "javascript:alert(1)"}, {"task": "login"}):
        assert client.post("/api/run", json=start).status_code == 422
    assert client.post("/api/run", json={"task": "submit"}).status_code == 422


def test_jobs_are_listed_searched_and_decided(client: TestClient, data_dir: Path) -> None:
    assert client.get("/api/jobs", params={"view": "waiting"}).json()["total"] == 0
    waiting = client.get("/api/jobs", params={"view": "unchecked"}).json()
    assert waiting["total"] == 2
    # The role the user wants comes first, although the other one was found later.
    assert [job["id"] for job in waiting["jobs"]] == [1, 3]
    assert waiting["jobs"][0]["match"]["percent"] > waiting["jobs"][1]["match"]["percent"]
    shown = client.get("/api/jobs/1").json()["match"]
    assert shown["estimate"] is True
    assert "The title is one of your roles." in shown["why"]
    assert client.get("/api/jobs", params={"q": "engineer"}).json()["jobs"][0]["id"] == 1
    assert client.get("/api/jobs", params={"q": "%"}).json()["total"] == 0
    assert client.get("/api/jobs/1").json()["portals"] == ["linkedin"]
    assert client.get("/api/jobs/99").status_code == 404

    def decide(job: int, decision: str) -> int:
        return client.post(f"/api/jobs/{job}/decision", json={"decision": decision}).status_code

    assert decide(1, "skip") == 200
    assert client.get("/api/jobs", params={"view": "skipped"}).json()["total"] == 1
    assert decide(1, "retry") == 200
    assert decide(2, "applied") == 200
    assert decide(2, "skip") == 422  # only the user can take it back, on purpose
    assert decide(1, "undo") == 422
    assert decide(2, "undo") == 200
    assert client.get("/api/jobs/2").json()["status"] == "AWAITING_REVIEW"
    assert decide(2, "applied") == 200
    assert client.get("/api/overview").json()["counts"] == {"APPLIED": 1, "DISCOVERED": 2}


def read_as(data_dir: Path, job_id: int, status: JobStatus, **experience: Any) -> None:
    """As if the description of this job had been read."""
    config = load_settings(data_dir / "config.json", Config)
    profile = load_settings(data_dir / "profile.json", Profile)
    skills = [AnyOfSkills(any_of=["Python"]), AnyOfSkills(any_of=["Rust"])]
    needs = Requirements(experience=Experience(**experience), required_skills=skills)
    with closing(open_database(data_dir / DATABASE_NAME)) as conn:
        JobStore(conn).set_status(job_id, status, filter_hash=filter_hash(config, profile))
        conn.execute(
            "UPDATE jobs SET jd_text = 'Text', requirements_json = ? WHERE id = ?",
            (needs.model_dump_json(), job_id),
        )


def test_only_jobs_whose_description_suits_the_user_are_waiting(
    client: TestClient, data_dir: Path
) -> None:
    knows_python = PROFILE.model_copy(update={"skills": ["Python"]})
    save_settings(data_dir / "profile.json", knows_python)
    read_as(data_dir, 1, JobStatus.READY, min_years=0, max_years=2)
    waiting = client.get("/api/jobs", params={"view": "waiting"}).json()
    assert [job["id"] for job in waiting["jobs"]] == [1]
    assert waiting["jobs"][0]["needs"] == "0-2 years, 1 of 2 skills"
    unchecked = client.get("/api/jobs", params={"view": "unchecked"}).json()
    assert [job["id"] for job in unchecked["jobs"]] == [3]
    overview = client.get("/api/overview").json()
    assert (overview["waiting"], overview["unchecked"]) == (1, 1)


def test_started_applications_to_unsuitable_jobs_are_named_and_can_be_given_up(
    client: TestClient, data_dir: Path
) -> None:
    read_as(data_dir, 1, JobStatus.AWAITING_REVIEW, min_years=10)
    read_as(data_dir, 2, JobStatus.APPLIED, min_years=10)
    with closing(open_database(data_dir / DATABASE_NAME)) as conn:  # its text was never read
        conn.execute(
            "UPDATE jobs SET title = 'AI Engineer', status = 'AWAITING_REVIEW' WHERE id = 3"
        )
    listed = client.get("/api/jobs", params={"view": "review"}).json()
    assert listed["doubts"] == 1
    assert {job["id"]: bool(job["doubt"]) for job in listed["jobs"]} == {1: True, 3: False}
    assert "Needs 10+ years" in client.get("/api/jobs/1").json()["doubt"]

    assert client.post("/api/jobs/unsuitable").json() == {"moved": 1}
    assert client.post("/api/jobs/unsuitable").json() == {"moved": 0}
    job = client.get("/api/jobs/1").json()
    assert (job["status"], job["reason_code"]) == ("SKIPPED_FILTER", "EXPERIENCE_MISMATCH")
    assert "Needs 10+ years" in job["reason_detail"]
    assert client.get("/api/jobs/2").json()["status"] == "APPLIED"
    assert client.get("/api/jobs", params={"view": "review"}).json()["total"] == 1


def test_the_export_cannot_carry_formulas(client: TestClient) -> None:
    text = client.get("/api/jobs/export").text
    assert "'=cmd()" in text
    assert ",=cmd()" not in text


def test_only_resumes_in_their_folder_are_served(client: TestClient, data_dir: Path) -> None:
    folder = data_dir / "tailored_resumes"
    folder.mkdir()
    (folder / "good.pdf").write_bytes(b"%PDF-1.4")
    (data_dir / "secret.pdf").write_bytes(b"secret")
    with closing(open_database(data_dir / DATABASE_NAME)) as conn:
        for path in (folder / "good.pdf", folder / ".." / "secret.pdf"):
            JobStore(conn).add_resume(1, "main", "{}", str(path), "model")
    resume = client.get("/api/resumes/1.pdf")
    assert resume.content == b"%PDF-1.4"
    # Only our own page may show it in a frame.
    assert resume.headers["content-security-policy"] == "frame-ancestors 'self'"
    assert client.get("/api/resumes/2.pdf").status_code == 404
    assert client.get("/api/resumes/3.pdf").status_code == 404


def test_only_the_ticked_kinds_of_jobs_are_listed(client: TestClient, data_dir: Path) -> None:
    save_settings(data_dir / "profile.json", PROFILE.model_copy(update={"skills": ["Python"]}))
    read_as(data_dir, 1, JobStatus.READY, max_years=2)
    read_as(data_dir, 2, JobStatus.AWAITING_REVIEW, max_years=2)
    with closing(open_database(data_dir / DATABASE_NAME)) as conn:
        conn.execute("UPDATE jobs SET title = 'AI Engineer' WHERE id = 2")
        conn.execute("UPDATE jobs SET job_type = 'Internship' WHERE id = 3")

    def tick(*types: str) -> dict[str, Any]:
        response = client.put("/api/job-types", json={"types": types})
        assert response.status_code == 200
        overview: dict[str, Any] = response.json()
        chosen = [kind["name"] for kind in overview["job_types"] if kind["chosen"]]
        assert sorted(chosen) == sorted(types)
        return overview

    def waiting(view: str = "waiting") -> list[int]:
        found = client.get("/api/jobs", params={"view": view}).json()["jobs"]
        return [job["id"] for job in found]

    kinds = client.get("/api/overview").json()["job_types"]
    assert [kind["name"] for kind in kinds if kind["chosen"]] == ["Full-time"]
    assert (waiting(), waiting("unchecked")) == ([1], [])
    jobs = client.get("/api/jobs", params={"view": "waiting"}).json()["jobs"]
    assert jobs[0]["job_type"] == "Full-time"
    assert "jd_text" not in jobs[0]
    overview = tick("Internship")
    assert (overview["waiting"], overview["unchecked"]) == (0, 1)
    assert (waiting(), waiting("unchecked")) == ([], [3])
    assert client.get("/api/jobs/1").json()["reason_code"] == "JOB_TYPE_MISMATCH"
    # What was begun goes on, whatever is searched for now.
    assert client.get("/api/jobs/2").json()["status"] == "AWAITING_REVIEW"
    assert client.get("/api/jobs/2").json()["doubt"] is None
    assert client.get("/api/jobs", params={"view": "review"}).json()["doubts"] == 0
    tick("Full-time", "Contract")
    assert (waiting(), waiting("unchecked")) == ([1], [])
    tick()
    assert (waiting(), waiting("unchecked")) == ([1], [3])
    assert client.put("/api/job-types", json={"types": ["Volunteer"]}).status_code == 422


def test_kinds_of_jobs_are_ticked_on_the_page(
    address: tuple[str, Runner], browser: Browser, data_dir: Path
) -> None:
    url, _ = address
    page = browser.new_page()
    page.goto(f"{url}/?token=launch")
    kinds = page.get_by_role("group", name="Kinds of jobs")
    expect(kinds.get_by_label("Full-time")).to_be_checked()
    expect(kinds).to_contain_text("Only these are searched for")
    kinds.get_by_label("Full-time").uncheck()
    expect(kinds).to_contain_text("Nothing is ticked")
    page.reload()
    expect(kinds).to_contain_text("Nothing is ticked")
    kinds.get_by_label("Internship").check()
    expect(kinds).to_contain_text("Only these are searched for")
    kinds.get_by_label("Contract").check()
    expect(kinds.get_by_label("Contract")).to_be_enabled()
    page.reload()
    expect(kinds.get_by_label("Internship")).to_be_checked()
    expect(kinds.get_by_label("Contract")).to_be_checked()
    expect(kinds.get_by_label("Full-time")).not_to_be_checked()
    assert load_settings(data_dir / "config.json", Config).job_types == ["Internship", "Contract"]
    page.goto(f"{url}/#settings")
    expect(page.get_by_label("Internship")).to_be_checked()
    page.close()


def test_changed_settings_sort_the_known_jobs_at_once(client: TestClient, data_dir: Path) -> None:
    config = client.get("/api/config").json()
    client.put("/api/profile", json=client.get("/api/profile").json() | {"skills": ["Python"]})
    needs = Requirements(
        required_skills=[AnyOfSkills(any_of=["Python"]), AnyOfSkills(any_of=["Java"])]
    )
    with closing(open_database(data_dir / DATABASE_NAME)) as conn:
        link = "https://jobs.lever.co/acme/0c1d2e3f-1111-2222-3333-444455556669"
        job_id = (
            JobStore(conn).record(JobPosting(portal="lever", url=link, title="AI Engineer")).job_id
        )
        settings, profile = (
            load_settings(data_dir / "config.json", Config),
            load_settings(data_dir / "profile.json", Profile),
        )
        JobVerifier(conn, settings, profile, lambda _: needs).verify(job_id, "Python, Java. " * 30)

    def status() -> str:
        return str(client.get(f"/api/jobs/{job_id}").json()["status"])

    assert status() == "READY"
    client.put("/api/config", json=config | {"min_match_percent": 95})
    assert status() == "SKIPPED_FILTER"
    client.put("/api/config", json=config)
    assert status() == "READY"


def test_settings_are_checked_before_they_are_saved(client: TestClient, data_dir: Path) -> None:
    config = client.get("/api/config").json()
    response = client.put("/api/config", json=config | {"posted_within_hours": 12})
    assert response.status_code == 200
    assert load_settings(data_dir / "config.json", Config).posted_within_hours == 12
    limits = {"posted_within_hours_by_site": {"unstop": 48, "naukri": None}}
    saved = client.put("/api/config", json=config | {"posted_within_hours": 12} | limits).json()
    assert saved["posted_within_hours_by_site"] == {"unstop": 48}
    wrong = client.put("/api/config", json=config | {"posted_within_hours": 0})
    assert wrong.status_code == 422
    assert "posted_within_hours" in wrong.json()["detail"]
    assert load_settings(data_dir / "config.json", Config).posted_within_hours == 12

    profile = client.get("/api/profile").json()
    assert client.put("/api/profile", json=profile | {"skills": ["Go"]}).json()["skills"] == ["Go"]


def test_resume_points_are_corrected_and_confirmed(client: TestClient, data_dir: Path) -> None:
    entry = client.get("/api/resume").json()["experience"][0]
    points = {"company": entry["company"], "bullets": [" Cleaned\n data. ", ""], "confirmed": True}
    path = "/api/resume/experience/0"
    assert client.put(path, json=points | {"company": "Other"}).status_code == 409
    assert client.put(path, json=points | {"bullets": [" "]}).status_code == 422
    assert client.put(path, json=points).status_code == 200
    saved = load_resume(data_dir).experience[0]
    assert (saved.bullets, saved.confirmed) == (["Cleaned data."], True)
    assert client.get("/api/overview").json()["unconfirmed"] == []


def test_the_rest_of_the_resume_can_be_edited(client: TestClient, data_dir: Path) -> None:
    resume = client.get("/api/resume").json()
    resume["summary"] = "New summary."
    resume["projects"][0]["technologies"] = ["Go"]
    # Points of jobs need their own confirmation, so they cannot slip in here.
    resume["experience"][0] |= {"bullets": ["Led 40 people."], "confirmed": True}
    assert client.put("/api/resume", json=resume).status_code == 200
    saved = load_resume(data_dir)
    assert (saved.summary, saved.projects[0].technologies) == ("New summary.", ["Go"])
    assert not saved.experience[0].confirmed
    assert saved.experience[0].bullets == RESUME.experience[0].bullets


def test_other_wordings_wait_for_a_confirmation(client: TestClient, data_dir: Path) -> None:
    path, point = "/api/resume/versions", RESUME.experience[0].bullets[0]
    assert client.get(path).json()["unconfirmed"] == []
    versions = Versions(points=[PointVersions(point=point, data="Cleaned sales data.")])
    # The page cannot call something confirmed on the side.
    versions.confirmed = ["Cleaned sales data."]
    body = {"versions": versions.model_dump(), "confirmed": False}
    assert client.put(path, json=body).json()["unconfirmed"] == ["Cleaned sales data."]
    assert client.get("/api/overview").json()["new_versions"] == 1
    assert client.put(path, json=body | {"confirmed": True}).json()["unconfirmed"] == []
    assert client.get("/api/overview").json()["new_versions"] == 0

    # When the user rewrites the point, its other wordings may no longer be true.
    entry = client.get("/api/resume").json()["experience"][0]
    bullets = ["Cleaned 20,000+ records using Python.", *entry["bullets"][1:]]
    points = {"company": entry["company"], "bullets": bullets, "confirmed": True}
    assert client.put("/api/resume/experience/0", json=points).status_code == 200
    changed = load_versions(data_dir)
    assert changed.of(bullets[0]) == {"data": "Cleaned sales data."}
    assert changed.unconfirmed == ["Cleaned sales data."]


def test_a_skill_that_another_covers_can_be_refused(client: TestClient, data_dir: Path) -> None:
    save_settings(data_dir / "profile.json", Profile(skills=["Excel"]))
    assert client.get("/api/resume/skills").json() == []
    with closing(open_database(data_dir / DATABASE_NAME)) as conn:
        links = [SkillLink("VLOOKUP", "Excel", Relation.PART), SkillLink("Go", "", Relation.NONE)]
        SkillLinks(conn, ["Excel"]).save(links)
    [covered] = client.get("/api/resume/skills").json()
    assert covered == {"wanted": "VLOOKUP", "held": "Excel", "relation": "part"}
    refuse = "/api/resume/skills/refuse"
    assert client.post(refuse, json={"wanted": "VLOOKUP"}).json() == []
    assert client.post(refuse, json={"wanted": ""}).status_code == 422


def test_wordings_follow_a_rewritten_project_too(client: TestClient, data_dir: Path) -> None:
    point = RESUME.projects[0].bullets[0]
    versions = Versions(points=[PointVersions(point=point, ai="Built an AI search tool.")])
    save_versions(data_dir, versions, confirm=True)
    resume = client.get("/api/resume").json()
    resume["projects"][0]["bullets"][0] = "Built a search page."
    assert client.put("/api/resume", json=resume).status_code == 200
    assert load_versions(data_dir).points[0].point == "Built a search page."
    assert load_versions(data_dir).unconfirmed == ["Built an AI search tool."]


def test_an_ai_key_is_tested_saved_encrypted_and_never_returned(
    client: TestClient, data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    works = False
    real = httpx2.Client

    def reply(request: httpx2.Request) -> httpx2.Response:
        if not works:
            return httpx2.Response(401)
        if request.method == "GET":
            return httpx2.Response(200, json={"data": [{"id": "gpt-6-luna"}]})
        choice = {"message": {"content": '{"word": "ready"}'}, "finish_reason": "stop"}
        usage = {"prompt_tokens": 100, "completion_tokens": 20}
        return httpx2.Response(200, json={"choices": [choice], "usage": usage})

    def fake(**_: object) -> httpx2.Client:
        return real(transport=httpx2.MockTransport(reply))

    monkeypatch.setattr(httpx2, "Client", fake)
    key = "sk-proj-" + "a1" * 15
    for wrong in ("hello", key):
        response = client.post("/api/ai/keys/openai", json={"key": wrong})
        assert response.status_code == 422
        assert wrong not in response.text
    assert client.post("/api/ai/keys/unknown", json={"key": key}).status_code == 404
    assert not client.get("/api/overview").json()["ai_ready"]

    works = True
    response = client.post("/api/ai/keys/openai", json={"key": f" OPENAI_API_KEY={key} "})
    assert response.json() == {"cost": 0.00002}
    assert client.get("/api/overview").json()["ai_spent"] == 0.00002
    assert load_ai_settings(data_dir).keys["openai"].get_secret_value() == key
    assert key.encode() not in (data_dir / "openai.secret").read_bytes()
    assert key not in response.text + client.get("/api/ai").text

    assert client.delete("/api/ai/keys/openai").json() == {"has_key": False}
    assert not client.get("/api/overview").json()["ai_ready"]


def test_the_model_for_each_kind_of_work_can_be_chosen(
    client: TestClient, data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GROQ_API_KEY", "gsk_" + "a1" * 15)

    def writing(ai: Any) -> Any:
        return next(task for task in ai["tasks"] if task["key"] == "write")

    ai = client.get("/api/ai").json()
    assert [p["key"] for p in ai["providers"] if p["has_key"]] == ["groq"]
    assert not any(p["can_forget"] for p in ai["providers"])  # it was not saved here
    work = writing(ai)
    assert (work["chosen"], work["automatic"][0]["id"]) == (None, "openai/gpt-oss-120b")
    assert {m["id"] for m in work["models"] if m["has_key"]} == {
        "openai/gpt-oss-20b",
        "openai/gpt-oss-120b",
    }

    choice = {"task": "write", "model": "openai/gpt-oss-20b"}
    assert writing(client.post("/api/ai/models", json=choice).json())["chosen"] == choice["model"]
    assert load_choices(data_dir) == {AiTask.WRITE: "openai/gpt-oss-20b"}
    assert client.post("/api/ai/models", json=choice | {"model": "x"}).status_code == 422
    assert client.post("/api/ai/models", json=choice | {"task": "sing"}).status_code == 422
    assert writing(client.post("/api/ai/models", json={"task": "write"}).json())["chosen"] is None


def test_the_login_for_company_sites_is_never_returned(client: TestClient, data_dir: Path) -> None:
    empty = client.get("/api/site-login").json()
    assert (empty["saved"], empty["creates_accounts"], empty["asks_first"]) == (False, False, True)
    login = {"email": " asha@example.com ", "creates_accounts": True, "asks_first": True}
    assert client.put("/api/site-login", json=login).status_code == 422  # no password yet
    secret = "made-up-Passw0rd!"  # noqa: S105
    wrong = client.put("/api/site-login", json=login | {"email": "asha", "password": secret})
    assert wrong.status_code == 422
    saved = client.put("/api/site-login", json=login | {"password": secret})
    assert saved.json()["saved"]
    assert secret not in wrong.text + saved.text + client.get("/api/site-login").text
    # The other choices can be changed without typing it again.
    changed = client.put("/api/site-login", json=login | {"creates_accounts": False}).json()
    assert (changed["email"], changed["creates_accounts"]) == ("asha@example.com", False)
    stored = load_site_login(data_dir)
    assert stored and stored.password == secret
    with closing(open_database(data_dir / DATABASE_NAME)) as conn:
        SiteAccounts(conn).record("acme.example", stored.email, AccountState.CREATED)
    assert client.get("/api/site-login").json()["accounts"][0]["site"] == "acme.example"
    assert not client.delete("/api/site-login").json()["saved"]
    assert load_site_login(data_dir) is None


def test_the_login_is_saved_on_the_accounts_page(
    address: tuple[str, Runner], browser: Browser, data_dir: Path
) -> None:
    page = browser.new_page()
    page.goto(f"{address[0]}/?token=launch#accounts")
    card = page.locator("#site-login")
    expect(card.get_by_label("Email")).to_have_value("asha@example.com")
    card.get_by_label("Password").fill("made-up-Passw0rd!")
    card.get_by_text("Create an account where").click()
    card.get_by_role("button", name="Save login").click()
    expect(card.get_by_text("Saved", exact=True)).to_be_visible()
    expect(card.get_by_label("Password")).to_have_value("")
    saved = load_site_login(data_dir)
    assert saved and saved.creates_accounts and saved.asks_first
    card.get_by_role("button", name="Forget it").click()
    expect(card.get_by_text("Not saved")).to_be_visible()
    assert load_site_login(data_dir) is None
    page.close()


def test_a_second_start_opens_the_page_of_the_first(
    address: tuple[str, Runner], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    opened: list[str] = []
    monkeypatch.setattr(webbrowser, "open", opened.append)
    monkeypatch.setattr(server, "PORT", int(address[0].rpartition(":")[2]))
    assert server.serve() == 0
    assert opened == [f"{address[0]}/"]
    assert "already open" in capsys.readouterr().out

    with closing(socket.socket()) as other:
        other.bind(("127.0.0.1", 0))
        other.listen()
        monkeypatch.setattr(server, "PORT", other.getsockname()[1])
        monkeypatch.setattr(server, "_is_running", lambda: False)
        assert server.serve() == 1
    assert "Another program" in capsys.readouterr().out


def test_a_running_copy_notices_an_update_and_restarts_when_idle(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    restarts: list[bool] = []
    client.app.state.restart = lambda: restarts.append(True)  # type: ignore[attr-defined]
    assert client.get("/api/update").json() == {"outdated": False}
    monkeypatch.setattr(api, "code_state", lambda: "new code")
    assert client.get("/api/update").json() == {"outdated": True}

    runner(client).start("next", lambda: len(ask_user(None, "Wait?")))
    wait_for(client, "WAITING")
    assert client.post("/api/restart").status_code == 409
    assert restarts == []
    client.post("/api/run/stop")
    wait_for(client, "IDLE")
    assert client.post("/api/restart").status_code == 200
    assert restarts == [True]


def test_code_state_follows_the_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(health, "get_bundle_dir", lambda: tmp_path)
    (tmp_path / "a.py").write_text("x = 1", encoding="utf-8")
    before = health.code_state()
    assert health.code_state() == before
    (tmp_path / "a.py").write_text("x = 2", encoding="utf-8")
    assert health.code_state() != before


def test_restart_runs_the_new_program_in_the_same_window(
    data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Program:
        waits = 0

        def __init__(self, command: list[str]) -> None:
            assert command[-1] == "job_copilot.main"
            with closing(socket.socket()) as probe:  # the old copy has let go of the port
                assert probe.connect_ex(("127.0.0.1", server.PORT)) != 0

        def wait(self) -> int:
            Program.waits += 1
            if Program.waits == 1:
                raise KeyboardInterrupt  # Ctrl+C reaches both, so wait for the new one to end
            return 5

    ended: Queue[object] = Queue()

    def press_restart(link: str) -> None:
        site = link.partition("/?")[0]
        try:
            with httpx2.Client(headers={"Origin": site}, trust_env=False, timeout=30) as page:
                page.get(link, follow_redirects=True)
                page.post(f"{site}/api/restart").raise_for_status()
        except Exception as error:  # the server would go on for ever, and nobody would know why
            ended.put(error)

    with closing(socket.socket()) as probe:
        probe.bind(("127.0.0.1", 0))
        monkeypatch.setattr(server, "PORT", probe.getsockname()[1])
    # Only for the server: Python itself starts a program when Windows is slow to tell its version.
    monkeypatch.setattr(server, "subprocess", SimpleNamespace(Popen=Program))
    monkeypatch.setattr(webbrowser, "open", press_restart)
    # In a thread of its own, because the browser tests keep an event loop in this one.
    threading.Thread(target=lambda: ended.put(server.serve()), daemon=True).start()
    assert ended.get(timeout=60) == 5


def test_answers_can_be_changed_and_forgotten(client: TestClient, data_dir: Path) -> None:
    with closing(open_database(data_dir / DATABASE_NAME)) as conn:
        AnswerBook(conn, CONTACT, PROFILE).remember("Open to relocating?", "No")
    [saved] = client.get("/api/answers").json()
    changed = client.put(f"/api/answers/{saved['id']}", json={"answer": "Yes"}).json()
    assert changed[0]["answer"] == "Yes"
    assert client.delete(f"/api/answers/{saved['id']}").json() == []


def test_changing_an_answer_changes_all_wordings_of_the_question(
    client: TestClient, data_dir: Path
) -> None:
    with closing(open_database(data_dir / DATABASE_NAME)) as conn:
        book = AnswerBook(conn, CONTACT, PROFILE)
        book.remember("Notice period", "30", instead_of="0")
        book.remember("Official notice period", "45", instead_of="30")
        book.remember("Shifts?", "Any")
    rows = {row["question"]: row for row in client.get("/api/answers").json()}
    changed = client.put(f"/api/answers/{rows['Notice period']['id']}", json={"answer": "60"})
    [notice, shifts] = changed.json()
    assert (notice["question"], notice["also"]) == ("Notice period", ["Official notice period"])
    assert (notice["answer"], shifts["answer"]) == ("60", "Any")
    left = client.delete(f"/api/answers/{notice['id']}").json()
    assert [row["question"] for row in left] == ["Shifts?"]


def test_a_profile_saved_later_replaces_corrected_answers(
    client: TestClient, data_dir: Path
) -> None:
    with closing(open_database(data_dir / DATABASE_NAME)) as conn:
        book = AnswerBook(conn, CONTACT, PROFILE)
        book.remember("Notice period", "30", instead_of="0")
        book.remember("Shifts?", "Any")
    profile = client.get("/api/profile").json()
    client.put("/api/profile", json=profile | {"skills": ["Go"]})
    assert len(client.get("/api/answers").json()) == 2  # another part of the profile
    client.put("/api/profile", json=profile | {"notice_period_days": 77})
    assert [row["question"] for row in client.get("/api/answers").json()] == ["Shifts?"]


@pytest.fixture
def address(data_dir: Path) -> Iterator[tuple[str, Runner]]:
    app = create_app("launch")
    with closing(socket.socket()) as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, port=port, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(0.02)
    yield f"http://127.0.0.1:{port}", app.state.runner
    server.should_exit = True
    thread.join(5)


def test_every_page_works_in_a_browser(address: tuple[str, Runner], browser: Browser) -> None:
    url, running = address
    context = browser.new_context()
    page = context.new_page()
    problems: list[str] = []
    page.on("pageerror", lambda error: problems.append(str(error)))
    page.on("console", lambda m: problems.append(m.text) if m.type == "error" else None)

    page.goto(f"{url}/?token=launch")
    assert page.url == f"{url}/"
    expect(page.get_by_role("heading", name="2 new jobs to check")).to_be_visible()

    answers: list[str] = []

    def work() -> int:
        answers.append(ask_user(None, "Apply to this job?", ("yes", "no")))
        return 0

    running.start("next", work)
    expect(page.get_by_text("Apply to this job?")).to_be_visible()
    page.get_by_role("button", name="No", exact=True).click()
    expect(page.get_by_role("button", name="Check them now")).to_be_visible()
    assert answers == ["no"]

    texts = {
        "insights": "What leads to answers",
        "costs": "Day by day",
        "answers": "No answers yet",
        "accounts": "Which model does what",
        "phone": "While the window is closed",
        "settings": "Changes apply after saving.",
    }
    for name, text in ({"resume": "Please check"} | texts).items():
        page.goto(f"{url}/#{name}")
        expect(page.get_by_text(text, exact=True)).to_be_visible()
        body = page.locator("main").inner_text()
        assert not any(leak in body for leak in ("[object", "null", "undefined", "false", "NaN"))

    page.goto(f"{url}/#accounts")
    expect(page.get_by_role("heading", name="Indeed")).to_be_visible()
    assert "being built" not in page.locator("main").inner_text()

    # A job from a stranger is shown as text and never runs.
    page.goto(f"{url}/#jobs")
    expect(page.get_by_text("Jobs appear here once their description was read")).to_be_visible()
    page.get_by_role("button", name="See those not checked yet").click()
    page.get_by_role("button", name="onerror").click()
    page.get_by_text("Full description").click()
    expect(page.locator(".jd")).to_have_text(ATTACK)
    assert page.evaluate("window.hacked") is None
    assert "[object" not in page.locator("main").inner_text()
    assert problems == []
    context.close()


def test_today_shows_how_far_the_jobs_are(address: tuple[str, Runner], browser: Browser) -> None:
    url, running = address
    page = browser.new_page()
    page.goto(f"{url}/?token=launch")
    steps = page.locator(".path").get_by_role("link")
    expect(steps).to_have_text(
        ["2To check", "0Suit you", "0Resume ready", "1To confirm", "0Applied"]
    )
    expect(page.locator(".path .next")).to_have_text("2To check")

    def work() -> int:
        say("Reading the first job")
        ask_user(None, "Go on?", ("yes",))
        return 0

    running.start("check", work)
    expect(page.get_by_role("heading", name="Your turn")).to_be_visible()
    expect(page.get_by_label("What JobCopilot did")).to_contain_text("Reading the first job")
    page.get_by_role("button", name="Yes", exact=True).click()
    expect(page.get_by_text("What the last run did")).to_be_visible()

    steps.first.click()
    expect(page.get_by_role("button", name="Not checked")).to_have_attribute("aria-pressed", "true")


def test_the_look_is_kept(address: tuple[str, Runner], browser: Browser, data_dir: Path) -> None:
    url, _ = address
    page = browser.new_page()
    page.goto(f"{url}/?token=launch")
    page.goto(f"{url}/#settings")
    expect(page.locator("html")).to_have_attribute("data-look", "night")
    save = page.get_by_role("button", name="Save settings")
    expect(save).to_be_visible()
    page.get_by_role("button", name="Day look").click()
    expect(page.locator("html")).to_have_attribute("data-look", "day")
    save.click()  # the settings of this page were read before the change
    expect(page.locator("#toast")).to_contain_text("Saved")
    assert load_settings(data_dir / "config.json", Config).look == "day"
    page.reload()
    expect(page.locator("html")).to_have_attribute("data-look", "day")
    assert page.evaluate("fetch('/').then((r) => r.text())").count('data-look="day"') == 1
    page.close()


@pytest.mark.parametrize("size", [(900, 600), (1536, 776), (2560, 1300)])
def test_the_page_uses_the_whole_window(
    address: tuple[str, Runner], browser: Browser, size: tuple[int, int]
) -> None:
    url, _ = address
    page = browser.new_page(viewport={"width": size[0], "height": size[1]})
    page.goto(f"{url}/?token=launch")
    for name in (
        "today",
        "jobs",
        "insights",
        "costs",
        "resume",
        "answers",
        "accounts",
        "phone",
        "settings",
    ):
        page.goto(f"{url}/#{name}")
        expect(page.locator("main h1")).to_be_visible()
        expect(page.locator("main[aria-busy]")).to_have_count(0)
        assert page.evaluate("document.body.scrollWidth <= document.body.clientWidth"), name
        box = page.locator("main").bounding_box()
        assert box
        assert box["width"] > size[0] * 0.8
    page.goto(f"{url}/#jobs/all")
    pane = page.locator(".pane").last
    expect(pane).to_be_visible()
    if size[0] >= 1000:  # both lists scroll on their own, so that nothing is below the window
        page.wait_for_function(
            "() => Math.abs(document.querySelector('.jobs').getBoundingClientRect().bottom"
            " - innerHeight) < 60"
        )
    page.close()


def test_what_goes_on_without_the_window_is_chosen_on_the_page(
    address: tuple[str, Runner], browser: Browser, data_dir: Path
) -> None:
    url, _ = address
    page = browser.new_page()
    page.goto(f"{url}/?token=launch")
    page.goto(f"{url}/#phone")
    page.get_by_text("Keep this laptop awake while it is plugged in").click()
    expect(page.get_by_label("Keep this laptop awake while it is plugged in")).to_be_checked()
    page.get_by_text("Keep JobCopilot running when I close the window").click()
    expect(page.get_by_label("Keep JobCopilot running when I close")).not_to_be_checked()
    expect(page.locator("[name=stays]")).to_be_focused()
    assert load_background(data_dir) == Background(stays=False, keeps_awake=True)
    page.get_by_role("button", name="End JobCopilot").click()
    expect(page.get_by_role("heading", name="JobCopilot has ended")).to_be_visible()
    page.close()


def test_a_long_page_lists_its_parts(address: tuple[str, Runner], browser: Browser) -> None:
    url, _ = address
    page = browser.new_page(viewport={"width": 1280, "height": 800})
    page.goto(f"{url}/?token=launch")
    page.goto(f"{url}/#settings")
    pace = page.get_by_role("heading", name="Pace and cost")
    expect(pace).not_to_be_in_viewport()
    parts = page.get_by_role("navigation", name="On this page")
    parts.get_by_role("button", name="Pace and cost").click()
    expect(pace).to_be_in_viewport()
    assert page.url.endswith("#settings")


def test_cities_and_roles_are_suggested(
    address: tuple[str, Runner], browser: Browser, data_dir: Path
) -> None:
    url, _ = address
    page = browser.new_page()
    page.goto(f"{url}/?token=launch")
    config = page.evaluate("fetch('/api/config').then((r) => r.json())")
    config |= {"job_titles": ["AI Engineer"], "preferred_locations": ["Pune"]}
    save_settings(data_dir / "config.json", Config.model_validate(config))
    page.goto(f"{url}/#settings")

    cities = page.get_by_label("Add to Cities")
    expect(page.get_by_role("button", name="Add Bengaluru")).to_be_visible()
    expect(page.get_by_role("button", name="Add Pune")).to_have_count(0)
    cities.fill("bang")  # the old name finds the city too
    options = page.get_by_role("option")
    expect(options).to_have_text(["Bengalurualso Bangalore \u00b7 Karnataka"])
    cities.press("Enter")
    expect(page.get_by_role("button", name="Remove Bengaluru")).to_be_visible()
    expect(page.get_by_role("button", name="Add Bengaluru")).to_have_count(0)
    cities.fill("ban")
    options.filter(has_text="Varanasi").click()
    cities.fill("pun")
    expect(page.get_by_text("Already in your list: Pune.")).to_be_visible()
    cities.fill("London")
    expect(page.get_by_text("No city in India by that name")).to_be_visible()

    roles = page.get_by_label("Add to Roles")
    roles.click()  # what is half typed among the cities is not added
    expect(page.get_by_role("button", name="Remove London")).to_have_count(0)
    page.get_by_role("button", name="Add LLM Engineer").click()
    expect(page.get_by_role("button", name="Add LLM Engineer")).to_have_count(0)
    roles.fill("Barista")
    roles.press("Enter")
    page.get_by_role("button", name="Save settings").click()
    expect(page.locator("#toast")).to_contain_text("Saved")
    saved = load_settings(data_dir / "config.json", Config)
    assert saved.preferred_locations == ["Pune", "Bengaluru", "Varanasi"]
    assert saved.job_titles == ["AI Engineer", "LLM Engineer", "Barista"]
    page.close()


def test_unsuitable_applications_are_moved_only_after_a_confirmation(
    address: tuple[str, Runner], browser: Browser, data_dir: Path
) -> None:
    url, _ = address
    read_as(data_dir, 1, JobStatus.AWAITING_REVIEW, min_years=10)
    page = browser.new_page()
    page.goto(f"{url}/?token=launch")
    page.goto(f"{url}/#jobs/review")
    expect(page.locator(".list").get_by_text("Does not suit you: Needs 10+ years")).to_be_visible()
    page.once("dialog", lambda box: box.dismiss())
    page.get_by_role("button", name="Move them to Skipped").click()
    page.wait_for_timeout(200)
    assert status_of(data_dir, 1) == "AWAITING_REVIEW"
    page.once("dialog", lambda box: box.accept())
    page.get_by_role("button", name="Move them to Skipped").click()
    expect(page.get_by_text("moved to Skipped")).to_be_visible()
    assert status_of(data_dir, 1) == "SKIPPED_FILTER"
    page.close()


def status_of(data_dir: Path, job_id: int) -> str:
    with closing(open_database(data_dir / DATABASE_NAME)) as conn:
        return str(JobStore(conn).get(job_id)["status"])


def test_a_resume_is_shown_over_the_page(
    address: tuple[str, Runner], browser: Browser, monkeypatch: pytest.MonkeyPatch
) -> None:
    url, _ = address
    page = browser.new_page()
    page.goto(f"{url}/?token=launch")
    page.goto(f"{url}/#resume")
    page.route("**/api/resume.pdf", lambda route: route.fulfill(body="the resume"))
    page.get_by_role("button", name="See it as a page").click()
    shown = page.get_by_role("dialog", name="Your general resume")
    expect(shown.frame_locator("iframe").get_by_text("the resume")).to_be_visible()
    shown.get_by_role("button", name="Close").click()
    expect(page.locator("dialog.pdf")).to_have_count(0)
    page.close()


def test_the_page_offers_a_restart_after_an_update(
    address: tuple[str, Runner], browser: Browser, monkeypatch: pytest.MonkeyPatch
) -> None:
    url, _ = address
    page = browser.new_page()
    page.goto(f"{url}/?token=launch")
    expect(page.get_by_role("heading", name="new jobs to check")).to_be_visible()
    expect(page.locator("#update")).to_be_hidden()

    # A copy from before there was a Restart button.
    page.route("**/api/update", lambda route: route.fulfill(status=404, json={}))
    page.goto(f"{url}/#accounts")
    expect(page.locator("#update")).to_contain_text("Press Ctrl+C")
    # Every site that is listed can be logged in to, also those without a search.
    listed = len(PORTAL_DOMAINS) - len(SET_ASIDE)
    expect(page.get_by_role("button", name="Log in", exact=True)).to_have_count(listed)
    expect(page.get_by_role("button", name="Restart")).to_have_count(0)
    page.unroute("**/api/update")

    monkeypatch.setattr(api, "code_state", lambda: "new code")
    page.route("**/api/restart", lambda route: route.fulfill(json={"restarting": True}))
    page.goto(f"{url}/#settings")
    page.get_by_role("button", name="Restart").click()
    expect(page.get_by_role("heading", name="opens again")).to_be_visible()
    page.close()


def held_back(page: Page, address: str) -> list[Route]:
    """Keep the answer to the first request to this address until the test lets it go."""
    held: list[Route] = []

    def answer(route: Route) -> None:
        if held:
            route.continue_()
        else:
            held.append(route)

    page.route(address, answer)
    return held


def wait_for_request(page: Page, held: list[Route]) -> None:
    for _ in range(200):
        if held:
            return
        page.wait_for_timeout(25)
    raise AssertionError("the page did not ask")


def test_a_page_opened_during_the_start_is_not_drawn_again(
    address: tuple[str, Runner], browser: Browser
) -> None:
    url, _ = address
    page = browser.new_page()
    held = held_back(page, "**/api/run?after=0")
    page.goto(f"{url}/?token=launch", wait_until="commit")
    wait_for_request(page, held)
    page.goto(f"{url}/#settings")
    page.get_by_label("Add to Roles").fill("Data Analyst")
    page.get_by_label("Add to Roles").press("Enter")
    held[0].continue_()
    page.wait_for_timeout(500)
    expect(page.get_by_label("Remove Data Analyst")).to_be_visible()
    page.close()


def test_a_slow_page_does_not_replace_a_newer_one(
    address: tuple[str, Runner], browser: Browser
) -> None:
    url, _ = address
    page = browser.new_page()
    held = held_back(page, "**/api/overview")
    page.goto(f"{url}/?token=launch", wait_until="commit")
    wait_for_request(page, held)
    page.goto(f"{url}/#answers")
    page.wait_for_timeout(300)
    held[0].continue_()
    page.wait_for_timeout(500)
    expect(page.get_by_role("heading", name="Answers", exact=True)).to_be_visible()
    page.close()


def test_the_page_saves_what_the_user_types(
    address: tuple[str, Runner], browser: Browser, data_dir: Path
) -> None:
    url, _ = address
    context = browser.new_context()
    page = context.new_page()
    page.goto(f"{url}/?token=launch")
    page.goto(f"{url}/#settings")
    page.get_by_label("Add to Roles").fill("Data Analyst")
    page.get_by_label("Add to Roles").press("Enter")
    page.get_by_label("Remove AI Engineer").click()
    page.get_by_label("Skills you must have").fill("55")
    page.get_by_label("Minimum pay").fill("4.5")
    page.get_by_role("button", name="Add a degree").click()
    page.get_by_label("Degree", exact=True).last.fill("Diploma")
    page.get_by_role("button", name="Save settings").click()
    expect(page.locator("#toast")).to_contain_text("Saved")
    profile = json.loads((data_dir / "profile.json").read_text(encoding="utf-8"))
    assert [school["degree"] for school in profile["education"]] == ["B.Tech", "Diploma"]
    config = json.loads((data_dir / "config.json").read_text(encoding="utf-8"))
    assert config["job_titles"] == ["Data Analyst"]
    assert config["min_skill_match"] == 0.55
    assert config["min_pay_lakhs"] == 4.5

    page.goto(f"{url}/#resume")
    page.get_by_label("Points", exact=False).last.fill("First\npoint.\n\nSecond point.")
    page.get_by_label("GitHub link").fill("https://github.com/asha-rao")
    page.get_by_role("button", name="Save resume").click()
    expect(page.locator("#toast")).to_contain_text("New resumes use this")
    assert load_resume(data_dir).contact.links[0].url == "https://github.com/asha-rao"
    assert load_resume(data_dir).projects[-1].bullets == ["First point.", "Second point."]
    context.close()


def test_the_page_lets_the_user_correct_and_confirm_new_texts(
    address: tuple[str, Runner], browser: Browser, data_dir: Path
) -> None:
    point = RESUME.experience[0].bullets[0]
    wordings = [
        PointVersions(point=point, data="Cleaned sales data."),
        PointVersions(point="A point that was deleted.", ai="Hidden."),
    ]
    versions = Versions(points=wordings, closings=["Likes data."])
    save_versions(data_dir, versions, confirm=False)
    url, _ = address
    page = browser.new_page()
    page.goto(f"{url}/?token=launch")
    expect(page.get_by_role("heading", name="Check the texts for different jobs")).to_be_visible()

    page.goto(f"{url}/#resume")
    card = page.locator("section", has=page.get_by_role("heading", name="For different jobs"))
    expect(card.get_by_text("3 to check")).to_be_visible()
    card.get_by_text("Acme & Sons").click()
    expect(card.get_by_label("For data jobs").first).to_have_value("Cleaned sales data.")
    card.get_by_label("For software jobs").first.fill("Wrote code that\ncleans records.")
    card.get_by_role("button", name="Save, confirm later").click()
    expect(page.get_by_text("Saved. New texts are used once you confirm them.")).to_be_visible()
    # Only what the page showed is left.
    assert load_versions(data_dir).unconfirmed == [
        "Cleaned sales data.",
        "Wrote code that cleans records.",
        "Likes data.",
    ]
    card.get_by_role("button", name="Everything here is true").click()
    expect(card.get_by_text("Confirmed", exact=True)).to_be_visible()

    saved = load_versions(data_dir)
    assert saved.unconfirmed == []
    assert [entry.point for entry in saved.points] == [point]
    wanted = {"data": "Cleaned sales data.", "software": "Wrote code that cleans records."}
    assert saved.of(point) == wanted
    page.close()
