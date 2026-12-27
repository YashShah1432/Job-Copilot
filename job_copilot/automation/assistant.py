"""Work through one application in the visible browser, pausing whenever the user is needed."""

import contextlib
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import BrowserContext, Error, Page

from job_copilot.automation.browser import current_page
from job_copilot.automation.click_guard import click_next, submissions_blocked
from job_copilot.automation.form_filler import (
    Letter,
    fill_form,
    is_letter_field,
    is_resume_upload,
)
from job_copilot.automation.form_reader import Field, read_form
from job_copilot.core.answers import AnswerBook
from job_copilot.core.application_email import find_application_email
from job_copilot.core.job_url import LOGIN_HOSTS

MAX_STEPS = 15
SETTLE_MS = 1000
FORM_WAIT_MS = 5000
CHECK_WAIT_SECONDS = 20

_BLOCKED_STATUS = (403, 429, 503)
_BLOCKED_TITLE = re.compile(
    r"just a moment|attention required|access denied|too many requests"
    r"|are you (?:a )?(?:human|robot)|verify you are human|captcha|security check",
    re.IGNORECASE,
)
_CHECK_TITLE = re.compile(r"just a moment", re.IGNORECASE)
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


type Ask = Callable[[Page, Report], None]


def assist(
    context: BrowserContext,
    url: str,
    book: AnswerBook,
    ask: Ask,
    *,
    company: str = "",
    resume: Path | None = None,
    on_login: Callable[[], None] = lambda: None,
) -> RunState:
    """Open the application at `url`, fill it and return the state it ended in. Never submits."""
    _require_https(url)
    if problem := open_page(context, url):
        ask(current_page(context), Report(problem))
        if problem is RunState.PAUSED_LOGIN:
            on_login()
            problem = open_page(context, url)
        else:
            problem = find_problem(current_page(context))
        if problem:
            # Trying again would only make a block worse.
            return problem
    return fill_open_form(context, book, ask, company=company, resume=resume)


def fill_open_form(
    context: BrowserContext,
    book: AnswerBook,
    ask: Ask,
    *,
    company: str = "",
    resume: Path | None = None,
    letter: Letter | None = None,
) -> RunState:
    """Fill the form in the newest tab, step by step. Never submits.

    `ask` shows a report to the user and returns once they have dealt with it.
    """
    moved_on = False
    for _ in range(MAX_STEPS):
        page = current_page(context)
        _settle(page)
        _require_https(page.url)
        if problem := find_problem(page):
            ask(page, Report(problem))
            if find_problem(current_page(context)):
                return problem
            continue

        result = fill_form(page, book, company, resume, letter)
        # Uploading once is enough, even if a step is shown again.
        if any(is_resume_upload(f) for f in result.filled):
            resume = None
        if any(f.kind == "file" and is_letter_field(f) for f in result.filled):
            letter = None
        questions = _questions(page)
        if not questions and moved_on:
            break  # the last step only shows a summary
        needed = [f for f in result.left if f.required]
        if needed or not questions:
            ask(page, Report(RunState.PAUSED_UNKNOWN_FIELD, result.filled, needed))
            _remember(page, result.left, book, company)
            page = current_page(context)
            if _questions(page) != questions:
                continue  # an answer revealed more questions, or the user moved on
        moved_on = bool(questions) and _go_to_next_step(page, questions)
        if not moved_on:
            break

    left = [f for f in read_form(page) if not f.value]
    ask(page, Report(RunState.PAUSED_REVIEW, result.filled, left))
    _remember(page, left, book, company)
    return RunState.PAUSED_REVIEW


def email_instead_of_form(context: BrowserContext) -> str | None:
    """The address to apply to, if the newest tab has no application form but asks for an email."""
    page = current_page(context)
    _settle(page)
    fields = read_form(page)
    # A search box or a newsletter does not make an application form.
    if len(fields) > 2 or any(f.in_popup or f.kind == "file" for f in fields):
        return None
    mail_links = page.locator("a[href^='mailto:' i]").evaluate_all(
        "links => links.map(a => `${a.innerText} ${decodeURIComponent(a.pathname)}`)"
    )
    return find_application_email("\n\n".join([page.locator("body").inner_text(), *mail_links]))


def open_page(context: BrowserContext, url: str) -> RunState | None:
    """Go to the page. Returns what stands in the way, if anything."""
    page = context.pages[-1] if context.pages else context.new_page()
    response = page.goto(url, wait_until="domcontentloaded")
    was_checked = _wait_for_check(page)
    _settle(page)
    if response and response.status in _BLOCKED_STATUS and not was_checked:
        return RunState.PAUSED_BLOCKED
    return find_problem(page)


def _require_https(url: str) -> None:
    parts = urlsplit(url)
    if parts.scheme != "https" and parts.hostname not in ("localhost", "127.0.0.1"):
        raise ValueError("Use a page that starts with https://, so your details stay private.")


def _wait_for_check(page: Page) -> bool:
    """Wait while a site checks the browser before it goes on by itself. Nothing else is done.

    Returns whether there was a check that ended.
    """
    was_shown = False
    deadline = time.monotonic() + CHECK_WAIT_SECONDS
    while time.monotonic() < deadline:
        with contextlib.suppress(Error):  # between the two pages
            if not _CHECK_TITLE.search(page.title()):
                return was_shown
            was_shown = True
        page.wait_for_timeout(250)
    return False


def _settle(page: Page) -> None:
    with contextlib.suppress(Error):
        page.wait_for_load_state("domcontentloaded")
        page.wait_for_selector("input, textarea, select", state="attached", timeout=FORM_WAIT_MS)
        page.wait_for_timeout(SETTLE_MS)


def find_problem(page: Page) -> RunState | None:
    """What stands in the way on the page that is open, if anything."""
    if _BLOCKED_TITLE.search(page.title()):
        return RunState.PAUSED_BLOCKED
    passwords = page.locator("input[type=password]").element_handles()
    address = urlsplit(page.url)
    is_login = address.hostname in LOGIN_HOSTS or _LOGIN_PATH.search(address.path)
    if is_login or any(p.is_visible() for p in passwords):
        return RunState.PAUSED_LOGIN
    return None


def _questions(page: Page) -> list[str]:
    return [f.question for f in read_form(page)]


def _go_to_next_step(page: Page, questions: list[str]) -> bool:
    in_dialog = any(f.in_popup for f in read_form(page))
    with submissions_blocked(page):
        if not click_next(page, in_dialog=in_dialog):
            return False
        page.wait_for_timeout(SETTLE_MS)
    return _questions(page) != questions


def _remember(page: Page, left: list[Field], book: AnswerBook, company: str) -> None:
    """Keep what the user typed into fields that were left blank."""
    typed = Typed(page, left)
    typed.look()
    typed.remember(book, company)


class Typed:
    """What the user types into fields that were left blank.

    The form is gone once it was sent, so call `look` often until then.
    """

    def __init__(self, page: Page, left: list[Field]) -> None:
        self._page = page
        self._blank = {f.question for f in left}
        self._seen: dict[str, Field] = {}

    def look(self) -> None:
        with contextlib.suppress(Error):  # closed, or between two pages
            for f in read_form(self._page):
                if f.question in self._blank and f.value and f.kind not in ("checkbox", "file"):
                    self._seen[f.question] = f

    def remember(self, book: AnswerBook, company: str) -> None:
        for f in self._seen.values():
            book.remember(f.question, f.value, company, long_text=f.kind == "long_text")
