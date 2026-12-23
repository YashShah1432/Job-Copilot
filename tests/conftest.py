import sqlite3
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from playwright.sync_api import Browser, Page, Route, sync_playwright

from job_copilot.core.database import open_database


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
def site(browser: Browser) -> Iterator[Callable[..., Page]]:
    """Open made-up pages, given as {url: html}. Every other address is blocked."""
    context = browser.new_context()
    context.set_default_timeout(5000)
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
