import contextlib
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from playwright.sync_api import BrowserContext, Page

from job_copilot import browser_commands
from job_copilot.browser_commands import company_from_url, fill_application, login_page
from job_copilot.core.database import DATABASE_NAME, open_database
from job_copilot.core.resume import load_resume
from job_copilot.main import launch_app
from tests.resume_data import RESUME


@pytest.fixture
def data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("JOB_COPILOT_DATA_DIR", str(tmp_path))
    draft = RESUME.model_copy(deep=True)
    draft.experience[0].confirmed = False
    (tmp_path / "base_resumes").mkdir()
    (tmp_path / "base_resumes" / "main.json").write_text(draft.model_dump_json(), encoding="utf-8")

    def no_browser(*_: object) -> None:
        raise AssertionError("the browser must not open")

    monkeypatch.setattr(browser_commands, "open_browser", no_browser)
    return tmp_path


def test_a_draft_resume_is_never_attached(
    data_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    draft = data_dir / "DRAFT_Resume_Acme.pdf"
    draft.write_bytes(b"%PDF")
    assert fill_application("https://jobs.example.com/1", str(draft), "") == 1
    assert "--confirm-points" in capsys.readouterr().out


def test_problems_are_reported_before_the_browser_opens(
    data_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert fill_application("https://jobs.example.com/1", str(data_dir / "none.pdf"), "") == 1
    assert "No such file" in capsys.readouterr().out
    assert launch_app(["--fill", "https://jobs.example.com/1"]) == 1
    assert "--init" in capsys.readouterr().out


def test_every_way_to_name_a_site_opens_its_login() -> None:
    assert login_page("naukri") == "https://www.naukri.com"
    assert login_page("acme.keka.com") == "https://acme.keka.com"
    assert login_page("https://acme.keka.com/login") == "https://acme.keka.com/login"


def test_closing_the_window_ends_the_run_cleanly(
    data_dir: Path,
    site: Callable[..., Page],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    url = "https://jobs.example.com/1"
    page = site({url: "<label>Email <input></label>"})
    open_database(data_dir / DATABASE_NAME).close()

    @contextlib.contextmanager
    def test_browser(_: object) -> Iterator[BrowserContext]:
        yield page.context

    monkeypatch.setattr(browser_commands, "open_browser", test_browser)
    monkeypatch.setattr(browser_commands, "wait_for_enter", lambda page, _: page.context.close())
    assert fill_application(url, None, "") == 1
    output = capsys.readouterr().out
    assert "filled in: Email" in output
    assert "window was closed" in output


def test_a_login_that_did_not_work_is_not_saved(
    data_dir: Path,
    site: Callable[..., Page],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    page = site({"https://www.naukri.com/": "<a href=x>Register</a>"})

    @contextlib.contextmanager
    def test_browser() -> Iterator[BrowserContext]:
        yield page.context

    monkeypatch.setattr(browser_commands, "open_browser", test_browser)
    monkeypatch.setattr(browser_commands, "wait_for_enter", lambda *_: None)
    assert launch_app(["--login", "naukri"]) == 1
    assert "nothing was saved" in capsys.readouterr().out
    assert not (data_dir / "cookies").exists()


@pytest.mark.parametrize(("reply", "confirmed"), [("yes", True), ("y", False), ("", False)])
def test_points_count_as_true_only_after_a_clear_yes(
    data_dir: Path, monkeypatch: pytest.MonkeyPatch, reply: str, confirmed: bool
) -> None:
    monkeypatch.setattr("builtins.input", lambda _: reply)
    assert launch_app(["--confirm-points"]) == (0 if confirmed else 1)
    assert load_resume(data_dir).experience[0].confirmed is confirmed
    # The previous version is kept.
    assert (data_dir / "base_resumes" / "main.json.bak").exists() is confirmed


@pytest.mark.parametrize(
    ("url", "company"),
    [
        ("https://jobs.lever.co/acme/123/apply", "acme"),
        ("https://job-boards.greenhouse.io/acme/jobs/1", "acme"),
        ("https://careers.example.com/jobs/1", "careers.example.com"),
        ("https://acme.keka.com/careers/1", "acme.keka.com"),
    ],
)
def test_the_company_is_read_from_the_link(url: str, company: str) -> None:
    assert company_from_url(url) == company
