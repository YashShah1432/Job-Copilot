"""Made-up surroundings for whole runs: a user who answers, and no real AI, compiler or login."""

import contextlib
import webbrowser
from collections.abc import Callable, Iterator, Sequence
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import BrowserContext, Page
from pydantic import SecretStr

from job_copilot import apply_commands, browser_commands, prepare_commands, search_commands
from job_copilot.ai.client import AiSettings
from job_copilot.automation.open_fields import OpenFields
from job_copilot.core.database import DATABASE_NAME, open_database
from job_copilot.core.phone_messages import Kind
from job_copilot.core.requirements import AnyOfSkills, Requirements
from job_copilot.core.settings import Config, save_settings
from job_copilot.core.vault import SessionVault
from tests.resume_data import RESUME
from tests.test_answers import CONTACT, PROFILE

AI_SETTINGS = AiSettings(keys={"groq": SecretStr("test")})
# None means that nobody answers, or that the user only did something in the browser, which has to
# be noticed.
Reply = str | Callable[[Page], str | None] | None


class User:
    """Plays the user: a reply for each question that contains the given text."""

    def __init__(self) -> None:
        self.replies: dict[str, Reply] = {}
        self.asked: list[str] = []
        self.about: list[tuple[Kind, str]] = []
        self.fields: OpenFields | None = None  # what the open question lets the user answer
        self.notice: Callable[[], str | None] | None = None  # of the question that is open

    def __call__(
        self,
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
        self.asked.append(question)
        self.about.append((kind, job))
        self.fields = fields
        self.notice = notice
        for part, reply in self.replies.items():
            if part in question:
                if isinstance(reply, str):
                    return reply
                if reply is not None:
                    assert page is not None
                    if (answer := reply(page)) is not None:
                        return answer
                assert notice is not None
                # As often as in a real wait, since several tabs are looked at in turn.
                return next(found for _ in range(20) if (found := notice()) is not None)
        return ""


class World:
    def __init__(self, data_dir: Path, user: User) -> None:
        self.data_dir = data_dir
        self.user = user
        self.ai_calls: list[str] = []
        self.logged_in = True
        # What the AI works out from earlier answers.
        self.worked_out: dict[str, str] = {}

    def notice(self) -> str | None:
        """What JobCopilot sees when it looks at the page during a question."""
        assert self.user.notice is not None
        return self.user.notice()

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
    def test_browser(_: object = None) -> Iterator[BrowserContext]:
        yield context

    def read(_: str) -> Requirements:
        world.ai_calls.append("read")
        return Requirements(required_skills=[AnyOfSkills(any_of=["Python"])])

    def make_pdf(*_: object, **__: object) -> Path:
        world.ai_calls.append("tailor")
        pdf = tmp_path / "Resume_Acme.pdf"
        pdf.write_bytes(b"%PDF-1.4 test")
        return pdf

    monkeypatch.setattr(prepare_commands, "open_browser", test_browser)
    monkeypatch.setattr(apply_commands, "open_browser", test_browser)
    monkeypatch.setattr(search_commands, "open_browser", test_browser)
    monkeypatch.setattr(apply_commands, "ask_user", world.user)
    monkeypatch.setattr(browser_commands, "ask_user", world.user)
    work_out = lambda _: lambda *_: world.worked_out  # noqa: E731
    monkeypatch.setattr(browser_commands, "AnswerReasoner", work_out)
    monkeypatch.setattr(prepare_commands, "load_ai_settings", lambda _: AI_SETTINGS)
    monkeypatch.setattr(prepare_commands, "JobReader", lambda _: read)
    monkeypatch.setattr(prepare_commands, "tailor", lambda *_: resume)
    monkeypatch.setattr(prepare_commands, "write_resume_pdf", make_pdf)
    monkeypatch.setattr(apply_commands, "write_email", lambda *_: "Dear Hiring Team,\n")
    monkeypatch.setattr(webbrowser, "open", lambda _: True)
    monkeypatch.delenv("GMAIL_APP_PASSWORD", raising=False)
    monkeypatch.setattr(SessionVault, "load", lambda *_: {} if world.logged_in else None)
    monkeypatch.setattr(SessionVault, "save", lambda *_: None)
    return world
