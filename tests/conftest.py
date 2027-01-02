import sqlite3
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import Browser, Page, Route, sync_playwright

from job_copilot import console
from job_copilot.automation import (
    assistant,
    ending,
    form_filler,
    history_fields,
    job_page,
    skill_fields,
)
from job_copilot.core import background, notification, phone_messages, schedule, tailscale
from job_copilot.core.database import open_database
from job_copilot.ui import runs, server
from tests.world import world  # noqa: F401 - a fixture for every file


@pytest.fixture(autouse=True)
def no_real_data(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """No test may reach the user's own data folder, notifications or scheduled tasks."""
    monkeypatch.setenv("JOB_COPILOT_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(schedule, "_schtasks", _refuse)
    monkeypatch.setattr(notification, "_show", _refuse)
    monkeypatch.setattr(background, "_startup_entry", lambda: None)
    monkeypatch.setattr(background, "_write_startup_entry", _refuse)
    monkeypatch.setattr(background, "_set_state", lambda _: None)
    monkeypatch.setattr(background, "seconds_unused", lambda: 0.0)
    monkeypatch.setattr(console, "seconds_unused", lambda: 0.0)
    monkeypatch.setattr(runs, "seconds_unused", lambda: 0.0)
    monkeypatch.setattr(phone_messages, "send_to", _refuse)  # to Google's service
    monkeypatch.setattr(tailscale, "_program", lambda: None)
    monkeypatch.setattr(server, "notify", lambda *_: False)
    monkeypatch.setattr(console, "notify", lambda *_: False)  # while a question waits


def _refuse(*_: object, **__: object) -> Any:
    raise AssertionError("A test tried to change Windows itself.")


@pytest.fixture(autouse=True)
def no_window(monkeypatch: pytest.MonkeyPatch) -> None:
    """No test may open JobCopilot's own window."""
    monkeypatch.setattr(server, "find_library", lambda: None)


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    return tmp_path / "job_copilot.db"


@pytest.fixture
def db(db_path: Path) -> Iterator[sqlite3.Connection]:
    conn = open_database(db_path)
    yield conn
    conn.close()


@pytest.fixture(scope="session")
def browser() -> Iterator[Browser]:
    with sync_playwright() as playwright:
        if not Path(playwright.chromium.executable_path).exists():
            pytest.skip("Chromium not installed")
        browser = playwright.chromium.launch(headless=True)
        yield browser
        browser.close()


@pytest.fixture
def site(browser: Browser, monkeypatch: pytest.MonkeyPatch) -> Iterator[Callable[..., Page]]:
    """Open made-up pages, given as {url: html}. Every other address is blocked."""
    # Local pages are ready at once, so the waits meant for real sites can be short.
    monkeypatch.setattr(assistant, "FORM_WAIT_MS", 300)
    monkeypatch.setattr(assistant, "SETTLE_MS", 200)
    monkeypatch.setattr(assistant, "RETRY_MS", 10)
    monkeypatch.setattr(assistant, "NOTICE_WAIT_MS", 0)
    monkeypatch.setattr(assistant, "EMPTY_WAIT_MS", 3000)
    monkeypatch.setattr(ending, "STEADY_SECONDS", dict.fromkeys(ending.How, 0.0))
    monkeypatch.setattr(ending, "SURE_SECONDS", 0.0)
    monkeypatch.setattr(ending, "PAUSE_SECONDS", 0.0)
    monkeypatch.setattr(form_filler, "UPLOAD_WAIT_MS", 200)
    monkeypatch.setattr(history_fields, "EMPTY_WAIT_SECONDS", 0.5)
    monkeypatch.setattr(skill_fields, "LOOKUP_SECONDS", 1.0)
    monkeypatch.setattr(skill_fields, "STALE_SECONDS", 0.5)
    monkeypatch.setattr(job_page, "JOB_WAIT_SECONDS", 1)
    monkeypatch.setattr(job_page, "LINK_WAIT_MS", 1500)
    context = browser.new_context()
    context.set_default_timeout(5000)
    context.set_default_navigation_timeout(20_000)  # many tests can run at once
    pages: dict[str, str] = {}

    def answer(route: Route) -> None:
        url = route.request.url
        if url in pages:
            route.fulfill(body=pages[url], content_type="text/html; charset=utf-8")
        else:
            route.abort()

    context.route("**/*", answer)

    def open_site(content: dict[str, str]) -> Page:
        pages.update(content)
        page = context.new_page()
        page.goto(next(iter(content)))
        return page

    yield open_site
    context.close()
