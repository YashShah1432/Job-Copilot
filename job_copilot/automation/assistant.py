"""Work through one application in the visible browser, pausing whenever the user is needed."""

import contextlib
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import BrowserContext, Error, Page

from job_copilot.automation.browser import current_page
from job_copilot.automation.click_guard import click_next, submissions_blocked
from job_copilot.automation.form_filler import fill_form
from job_copilot.automation.form_reader import Field, read_form
from job_copilot.core.answers import AnswerBook

MAX_STEPS = 15
SETTLE_MS = 1000
FORM_WAIT_MS = 5000

_BLOCKED_STATUS = (403, 429, 503)
_BLOCKED_TITLE = re.compile(
    r"just a moment|attention required|access denied|too many requests"
    r"|are you (?:a )?(?:human|robot)|verify you are human|captcha|security check",
    re.IGNORECASE,
)
_LOGIN_PATH = re.compile(r"/(?:log-?in|sign-?in|authwall)\b", re.IGNORECASE)


class RunState(StrEnum):
    PAUSED_LOGIN = "PAUSED_LOGIN"
    PAUSED_BLOCKED = "PAUSED_BLOCKED"
    PAUSED_UNKNOWN_FIELD = "PAUSED_UNKNOWN_FIELD"
    PAUSED_REVIEW = "PAUSED_REVIEW"


@dataclass
class Report:
    state: RunState
    filled: list[Field] = field(default_factory=list)
    left: list[Field] = field(default_factory=list)


def assist(
    context: BrowserContext,
    url: str,
    book: AnswerBook,
    ask: Callable[[Page, Report], None],
    *,
    company: str = "",
    resume: Path | None = None,
    on_login: Callable[[], None] = lambda: None,
) -> RunState:
    """Fill the application at `url` and return the state it ended in. It never submits.

    `ask` shows a report to the user and returns once they have dealt with it.
    """
    parts = urlsplit(url)
    if parts.scheme != "https" and parts.hostname not in ("localhost", "127.0.0.1"):
        raise ValueError("Use a link that starts with https://, so your details stay private.")

    if problem := _open(context, url):
        ask(current_page(context), Report(problem))
        if problem is RunState.PAUSED_LOGIN:
            on_login()
            problem = _open(context, url)
        else:
            problem = _find_problem(current_page(context))
        if problem:
            # Trying again would only make a block worse.
            return problem

    for _ in range(MAX_STEPS):
        page = current_page(context)
        result = fill_form(page, book, company, resume)
        questions = _questions(page)
        needed = [f for f in result.left if f.required]
        if needed or not questions:
            ask(page, Report(RunState.PAUSED_UNKNOWN_FIELD, result.filled, needed))
            _remember(page, result.left, book, company)
            page = current_page(context)
            if _questions(page) != questions:
                continue  # an answer revealed more questions, or the user moved on
        if not questions or not _go_to_next_step(page, questions):
            break

    left = [f for f in read_form(page) if not f.value]
    ask(page, Report(RunState.PAUSED_REVIEW, result.filled, left))
    _remember(page, left, book, company)
    return RunState.PAUSED_REVIEW


def _open(context: BrowserContext, url: str) -> RunState | None:
    page = context.pages[-1] if context.pages else context.new_page()
    response = page.goto(url, wait_until="domcontentloaded")
    with contextlib.suppress(Error):
        page.wait_for_selector("input, textarea, select", state="attached", timeout=FORM_WAIT_MS)
        page.wait_for_timeout(SETTLE_MS)
    if response and response.status in _BLOCKED_STATUS:
        return RunState.PAUSED_BLOCKED
    return _find_problem(page)


def _find_problem(page: Page) -> RunState | None:
    if _BLOCKED_TITLE.search(page.title()):
        return RunState.PAUSED_BLOCKED
    passwords = page.locator("input[type=password]").element_handles()
    if _LOGIN_PATH.search(urlsplit(page.url).path) or any(p.is_visible() for p in passwords):
        return RunState.PAUSED_LOGIN
    return None


def _questions(page: Page) -> list[str]:
    return [f.question for f in read_form(page)]


def _go_to_next_step(page: Page, questions: list[str]) -> bool:
    with submissions_blocked(page):
        if not click_next(page):
            return False
        page.wait_for_timeout(SETTLE_MS)
    return _questions(page) != questions


def _remember(page: Page, left: list[Field], book: AnswerBook, company: str) -> None:
    """Keep what the user typed into fields that were left blank."""
    blank = {f.question for f in left}
    for f in read_form(page):
        if f.question in blank and f.value and f.kind not in ("checkbox", "file"):
            book.remember(f.question, f.value, company, long_text=f.kind == "long_text")
