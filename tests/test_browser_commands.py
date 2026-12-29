import contextlib
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from playwright.sync_api import BrowserContext, Page

from job_copilot import browser_commands
from job_copilot.browser_commands import company_from_url, fill_application, login_page
from job_copilot.core.database import DATABASE_NAME, open_database
from job_copilot.core.resume import load_resume
from job_copilot.core.resume_versions import Versions, load_versions, save_versions
from job_copilot.core.vault import SessionVault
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
    assert login_page("naukri") == LOGIN
    assert login_page("unstop") == "https://unstop.com/auth/login"
    assert login_page("cutshort") == "https://cutshort.io/"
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
    monkeypatch.setattr(browser_commands, "ask_user", lambda page, *_, **__: page.context.close())
    assert fill_application(url, None, "") == 1
    output = capsys.readouterr().out
    assert "filled in: Email" in output
    assert "window was closed" in output


LOGIN = "https://www.naukri.com/nlogin/login"
HOME = "https://www.naukri.com/mnjuser/homepage"


@pytest.fixture
def login_site(
    site: Callable[..., Page], monkeypatch: pytest.MonkeyPatch
) -> Callable[[dict[str, str]], None]:
    monkeypatch.setattr(browser_commands, "LOGIN_WAIT_SECONDS", 4)
    monkeypatch.setattr(browser_commands, "LOGIN_SETTLE_SECONDS", 1)

    def use(pages: dict[str, str]) -> None:
        page = site(pages)

        @contextlib.contextmanager
        def test_browser() -> Iterator[BrowserContext]:
            yield page.context

        monkeypatch.setattr(browser_commands, "open_browser", test_browser)

    return use


def test_a_login_is_noticed_and_saved_by_itself(
    data_dir: Path, login_site: Callable[[dict[str, str]], None], monkeypatch: pytest.MonkeyPatch
) -> None:
    form = f"<input type=password><script>setTimeout(() => location = '{HOME}', 500)</script>"
    login_site({LOGIN: form, HOME: "<p>My profile</p>"})
    saved: list[str] = []
    monkeypatch.setattr(SessionVault, "save", lambda _, key, __: saved.append(key))
    assert launch_app(["--login", "naukri"]) == 0
    assert saved == ["naukri"]


@pytest.mark.parametrize(
    "pages",
    [
        {LOGIN: "<input type=password>"},
        {LOGIN: f"<script>location = '{HOME}'</script>", HOME: "<a href=x>Register</a>"},
        # A code or robot check comes after the password.
        {
            LOGIN: "<script>location = '/checkpoint/challenge'</script>",
            "https://www.naukri.com/checkpoint/challenge": "<p>Enter the code</p>",
        },
    ],
)
def test_an_unfinished_login_is_not_saved(
    data_dir: Path,
    login_site: Callable[[dict[str, str]], None],
    capsys: pytest.CaptureFixture[str],
    pages: dict[str, str],
) -> None:
    login_site(pages)
    assert launch_app(["--login", "naukri"]) == 1
    assert "nothing was saved" in capsys.readouterr().out
    assert not (data_dir / "cookies").exists()


@pytest.mark.parametrize(
    ("content", "saves"), [("<p>My profile</p>", True), ("<input type=password>", False)]
)
def test_on_other_sites_the_user_says_when_they_are_logged_in(
    data_dir: Path,
    login_site: Callable[[dict[str, str]], None],
    monkeypatch: pytest.MonkeyPatch,
    content: str,
    saves: bool,
) -> None:
    login_site({"https://jobs.weekday.works/": content})
    saved: list[str] = []
    monkeypatch.setattr(SessionVault, "save", lambda _, key, __: saved.append(key))
    monkeypatch.setattr(browser_commands, "wait_for_enter", lambda *_, **__: None)
    assert launch_app(["--login", "weekday"]) == (0 if saves else 1)
    assert saved == (["weekday"] if saves else [])


def test_practice_fills_the_form_and_remembers_nothing(
    data_dir: Path, site: Callable[..., Page], monkeypatch: pytest.MonkeyPatch
) -> None:
    context = site({"https://start.example.com/": "<p>Start</p>"}).context
    open_database(data_dir / DATABASE_NAME).close()
    asked: list[str] = []

    @contextlib.contextmanager
    def test_browser() -> Iterator[BrowserContext]:
        yield context

    def user(page: Page, question: str, *_: object, **__: object) -> str:
        asked.append(question)
        page.locator("#visa").fill("No idea")
        return ""

    monkeypatch.setattr(browser_commands, "open_browser", test_browser)
    monkeypatch.setattr(browser_commands, "ask_user", user)
    assert launch_app(["--practice"]) == 0
    page = context.pages[-1]
    assert page.locator("#email").input_value() == "asha@example.com"
    assert page.evaluate("window.submitted") == 0
    assert "submit it yourself" in asked[-1]
    with contextlib.closing(open_database(data_dir / DATABASE_NAME)) as conn:
        assert "No idea" not in "\n".join(conn.iterdump())


@pytest.mark.parametrize(("reply", "confirmed"), [("yes", True), ("y", False), ("", False)])
def test_points_count_as_true_only_after_a_clear_yes(
    data_dir: Path, monkeypatch: pytest.MonkeyPatch, reply: str, confirmed: bool
) -> None:
    monkeypatch.setattr("builtins.input", lambda _: reply)
    assert launch_app(["--confirm-points"]) == (0 if confirmed else 1)
    assert load_resume(data_dir).experience[0].confirmed is confirmed
    # The previous version is kept.
    assert (data_dir / "base_resumes" / "main.json.bak").exists() is confirmed


@pytest.mark.parametrize("reply", ["yes", "no"])
def test_new_texts_are_used_only_after_a_clear_yes(
    data_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    reply: str,
) -> None:
    save_versions(data_dir, Versions(closings=["Likes data."]), confirm=False)
    monkeypatch.setattr("builtins.input", lambda text: reply if "all of this" in text else "yes")
    assert launch_app(["--confirm-points"]) == (0 if reply == "yes" else 1)
    assert "- Likes data." in capsys.readouterr().out
    # The points of the jobs were confirmed on their own.
    assert load_resume(data_dir).unconfirmed == []
    assert load_versions(data_dir).unconfirmed == ([] if reply == "yes" else ["Likes data."])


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
