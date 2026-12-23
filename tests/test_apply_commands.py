"""The whole flow for one link, with the AI and the resume compiler replaced."""

import contextlib
import json
from collections.abc import Callable, Iterator
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import BrowserContext, Page

from job_copilot import apply_commands, browser_commands
from job_copilot.core.database import DATABASE_NAME, open_database
from job_copilot.core.jobs import JobStatus
from job_copilot.core.requirements import AnyOfSkills, Requirements
from job_copilot.core.settings import Config, save_settings
from job_copilot.core.vault import SessionVault
from job_copilot.main import launch_app
from tests.resume_data import RESUME
from tests.test_answers import CONTACT, PROFILE
from tests.test_job_page import EASY_APPLY, LINKEDIN, NAUKRI, job_data

Reply = str | Callable[[Page], str]


class User:
    """Plays the user: a reply for each question that contains the given text."""

    def __init__(self) -> None:
        self.replies: dict[str, Reply] = {}
        self.asked: list[str] = []

    def __call__(self, page: Page | None, question: str) -> str:
        self.asked.append(question)
        for part, reply in self.replies.items():
            if part in question:
                if isinstance(reply, str):
                    return reply
                assert page is not None
                return reply(page)
        return ""


class World:
    def __init__(self, data_dir: Path, user: User) -> None:
        self.data_dir = data_dir
        self.user = user
        self.ai_calls: list[str] = []
        self.logged_in = True

    def job(self) -> dict[str, Any]:
        with closing(open_database(self.data_dir / DATABASE_NAME)) as conn:
            return dict(conn.execute("SELECT * FROM jobs").fetchone() or {})

    def resumes(self) -> int:
        with closing(open_database(self.data_dir / DATABASE_NAME)) as conn:
            return int(conn.execute("SELECT count(*) FROM tailored_resumes").fetchone()[0])


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, site: Callable[..., Page]) -> World:
    monkeypatch.setenv("JOB_COPILOT_DATA_DIR", str(tmp_path))
    (tmp_path / "base_resumes").mkdir()
    resume = RESUME.model_copy(update={"contact": CONTACT})
    (tmp_path / "base_resumes" / "main.json").write_text(resume.model_dump_json(), encoding="utf-8")
    save_settings(tmp_path / "profile.json", PROFILE.model_copy(update={"skills": ["Python"]}))
    save_settings(tmp_path / "config.json", Config(job_titles=["AI Engineer"]))
    open_database(tmp_path / DATABASE_NAME).close()
    world = World(tmp_path, User())
    context = site({"https://start.example.com/": "<p>Start</p>"}).context

    @contextlib.contextmanager
    def test_browser(_: object) -> Iterator[BrowserContext]:
        yield context

    def read(_: str) -> Requirements:
        world.ai_calls.append("read")
        return Requirements(required_skills=[AnyOfSkills(any_of=["Python"])])

    def make_pdf(*_: object, **__: object) -> Path:
        world.ai_calls.append("tailor")
        pdf = tmp_path / "Resume_Acme.pdf"
        pdf.write_bytes(b"%PDF-1.4 test")
        return pdf

    monkeypatch.setattr(apply_commands, "open_browser", test_browser)
    monkeypatch.setattr(apply_commands, "ask_user", world.user)
    monkeypatch.setattr(browser_commands, "ask_user", world.user)
    monkeypatch.setattr(apply_commands, "load_ai_settings", lambda _: _Settings())
    monkeypatch.setattr(apply_commands, "JobReader", lambda _: read)
    monkeypatch.setattr(apply_commands, "tailor", lambda *_: resume)
    monkeypatch.setattr(apply_commands, "write_resume_pdf", make_pdf)
    monkeypatch.setattr(SessionVault, "load", lambda *_: {} if world.logged_in else None)
    monkeypatch.setattr(SessionVault, "save", lambda *_: None)
    return world


class _Settings:
    model = tailor_model = "test-model"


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
    order = ["Easy Apply", "Your answers are needed", "Check every answer", "Did you submit"]
    assert len(world.user.asked) == len(order)
    assert all(part in asked for part, asked in zip(order, world.user.asked, strict=True))
    assert world.job()["status"] == JobStatus.APPLIED
    assert (world.job()["company"], world.job()["title"]) == ("Acme", "AI Engineer")
    assert world.ai_calls == ["read", "tailor"]
    assert world.resumes() == 1
    # The search boxes and buttons behind the pop-up were left alone.
    assert page.evaluate("window.stray") is None
    assert page.locator("header input").first.input_value() == ""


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


def test_an_unsuitable_job_stops_before_a_resume_is_made(
    world: World, site: Callable[..., Page], capsys: pytest.CaptureFixture[str]
) -> None:
    site({NAUKRI: job_data(title="Plumber")})
    assert launch_app(["--apply", NAUKRI]) == 0
    assert "TITLE_MISMATCH" in capsys.readouterr().out
    assert world.ai_calls == []
    assert world.job()["status"] == JobStatus.SKIPPED_FILTER


def test_the_user_can_apply_to_an_unsuitable_job_anyway(
    world: World, site: Callable[..., Page]
) -> None:
    site({NAUKRI: job_data(title="Plumber")})
    world.user.replies = {"anyway": "yes", "Did you submit": "yes"}
    assert launch_app(["--apply", NAUKRI]) == 0
    assert world.ai_calls == ["read", "tailor"]
    assert world.job()["status"] == JobStatus.APPLIED


def test_an_unfinished_application_is_asked_about(world: World, site: Callable[..., Page]) -> None:
    site({NAUKRI: job_data()})
    assert launch_app(["--apply", NAUKRI]) == 0
    assert world.job()["status"] == JobStatus.AWAITING_REVIEW
    world.ai_calls.clear()
    world.user.replies = {"earlier": "yes"}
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
