"""Work through one application in the visible browser, pausing whenever the user is needed."""

import contextlib
import logging
import re
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum
from functools import partial
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import BrowserContext, Error, Page

from job_copilot.automation.account_page import AccountPage, is_application, read_account_form
from job_copilot.automation.browser import current_page
from job_copilot.automation.click_guard import (
    click_next,
    open_form,
    pass_notice,
    shows_account_link,
    shows_next,
    submissions_blocked,
    upload_with_button,
)
from job_copilot.automation.ending import (
    ApplicationEndedError,
    Ending,
    How,
    Watch,
    boards,
    lost_job,
    page_ending,
    shows_embedded_job,
    steady_ending,
)
from job_copilot.automation.form_filler import (
    Letter,
    add_missing_jobs,
    fill_form,
    is_in_list,
    is_letter_field,
    is_resume_upload,
    upload_file,
)
from job_copilot.automation.form_reader import Field, has_form, read_form
from job_copilot.automation.notices import (
    close_notices,
    describe_windows,
    give_location,
    is_loading,
    wait_for_notices,
)
from job_copilot.automation.open_fields import unanswered
from job_copilot.core.answers import AnswerBook
from job_copilot.core.application_email import find_application_email
from job_copilot.core.job_url import LOGIN_HOSTS, PORTAL_DOMAINS, identify_site
from job_copilot.core.text import normalise, without_accents

_LOG = logging.getLogger("job_copilot.login_steps")  # `steps_log` says where it is kept
MAX_STEPS = 30
MAX_CARDS = 3  # that appear only after a step was filled in
MAX_LOGIN_FIELDS = 12
MAX_LOOKS = 10
MAX_WAYS_IN = 4  # "Apply" on the company's page, then on its job system, then "Apply Manually"
SETTLE_MS = 1000
FORM_WAIT_MS = 5000
EMPTY_WAIT_MS = 20_000
UPLOAD_WAIT_MS = 10_000
STEP_WAIT_MS = 10_000  # until a site has saved one step and shows the next
LOADING_WAIT_MS = 20_000
_UPLOAD_NOT_SEEN = "The site did not show the new resume. Check that the right one is selected."
CHECK_WAIT_SECONDS = 20
CHECK_PATIENCE_SECONDS = 180.0  # until a site whose check nobody does is left
_CHECK_NOT_PASSED = "Its check for robots was not passed"
_NO_PASSWORD = (AccountPage.PHONE, AccountPage.SEND_CODE, AccountPage.CODE)
RETRY_MS = 3000
NOTICE_WAIT_MS = 2000
_REDRAWN = re.compile(r"destroyed|detached|DOM\.describeNode|not attached")
_NOT_REACHED = re.compile(r"net::ERR_(?!ABORTED)|Timeout \d+ms exceeded")

_BLOCKED_STATUS = (403, 429, 503)
_BLOCKED_TITLE = re.compile(
    r"just a moment|attention required|access denied|too many requests"
    r"|are you (?:a )?(?:human|robot)|verify you are human|captcha|security check",
    re.IGNORECASE,
)
_CHECK_TITLE = re.compile(r"just a moment", re.IGNORECASE)
_CHECK_HOST = "captcha-delivery.com"  # shows a slider in place of the page, as on SmartRecruiters
_STILL_LOADING = re.compile(r"(?:loading|please wait|redirecting)\b.{0,40}$", re.I | re.DOTALL)
_QUESTIONS_SHOWN = (
    "input:visible:not([type=search], [type=button], [type=submit]), select:visible,"
    " textarea:visible"
)
_LOGIN_HEADING = re.compile(
    r"(?:please )?(?:sign ?in|log ?in|sign ?up|register|create (?:an |your )?account|welcome back)"
    r"(?: (?:or|and|to|with|now|here|sign ?in|log ?in)\b.*)?"  # not "Login Systems Engineer"
)
_LOGIN_PATH = re.compile(r"/(?:log-?in|sign-?in|authwall)\b", re.IGNORECASE)


class RunState(StrEnum):
    PAUSED_LOGIN = "PAUSED_LOGIN"
    PAUSED_BLOCKED = "PAUSED_BLOCKED"
    PAUSED_UNKNOWN_FIELD = "PAUSED_UNKNOWN_FIELD"
    PAUSED_NEXT_STEP = "PAUSED_NEXT_STEP"
    PAUSED_REVIEW = "PAUSED_REVIEW"


@dataclass
class Report:
    state: RunState
    filled: list[Field] = field(default_factory=list)
    left: list[Field] = field(default_factory=list)
    # Whether the user did their part, so that nobody has to say so.
    is_done: Callable[[], bool] = lambda: False
    note: str = ""
    # Set by whoever shows the last step, if the user went on to yet another one.
    goes_on: bool = False
    # Notices how the application ended meanwhile.
    watch: Watch | None = None
    company: str = ""
    # Set if the user answered what was left in the dashboard, so that the form can go on.
    was_answered: bool = False


type Ask = Callable[[Page, Report], None]
# Gets past a login that is open. Returns whether the way is free now.
type LogIn = Callable[[BrowserContext], bool]


def assist(
    context: BrowserContext,
    url: str,
    book: AnswerBook,
    ask: Ask,
    *,
    company: str = "",
    resume: Path | None = None,
    on_login: Callable[[], None] = lambda: None,
    sign_in: LogIn = lambda _: False,
) -> RunState:
    """Open the application at `url`, fill it and return the state it ended in. Never submits.

    Raises ApplicationEndedError if it ended before, as `fill_open_form` does.
    """
    _require_https(url)
    problem = open_page(context, url)
    if problem is RunState.PAUSED_LOGIN and sign_in(context):
        on_login()
        problem = open_page(context, url)
    if problem:
        ask(current_page(context), Report(problem))
        if problem is RunState.PAUSED_LOGIN:
            on_login()
            problem = open_page(context, url)
        else:
            problem = find_problem(current_page(context))
        if problem:
            # Trying again would only make a block worse.
            return problem
    return fill_open_form(context, book, ask, company=company, resume=resume, sign_in=sign_in)


def fill_open_form(
    context: BrowserContext,
    book: AnswerBook,
    ask: Ask,
    *,
    company: str = "",
    resume: Path | None = None,
    letter: Letter | None = None,
    sign_in: LogIn = lambda _: False,
) -> RunState:
    """Fill the form in the newest tab, step by step. Never submits.

    `ask` shows a report to the user and returns once they have dealt with it. Raises
    ApplicationEndedError once the site shows that the application was sent or cannot be.
    """
    ask = partial(_ask_about, ask, company)
    moved_on = is_begun = False
    can_load = True
    looked_at: list[str] = []
    cards = 0
    go_to_form(context)
    for _ in range(MAX_STEPS):
        page = current_page(context)
        _settle(page)
        _require_https(page.url)
        if sign_in(context):
            go_to_form(context)
            continue
        if ending := steady_ending(page):
            raise ApplicationEndedError(ending)
        if problem := find_problem(page):
            # An account that was "created successfully" is no application.
            watch = Watch(page, can_be_sent=False)
            # Nothing is lost yet, so a check that nobody does need not hold up the other jobs.
            can_leave = problem is RunState.PAUSED_BLOCKED and not is_begun
            _show(ask, page, _wait_report(context, problem, can_leave=can_leave), watch)
            watch.stop_if_over()
            if find_problem(current_page(context)):
                if can_leave:
                    raise ApplicationEndedError(Ending(How.BLOCKED, _CHECK_NOT_PASSED))
                return problem
            continue

        clear_the_way(page)
        result = fill_form(page, book, company, resume, letter)
        is_begun = is_begun or bool(result.filled)
        # Uploading once is enough, even if a step is shown again.
        if any(is_resume_upload(f) for f in result.filled):
            resume = None
        if any(f.kind == "file" and is_letter_field(f) for f in result.filled):
            letter = None
        if any(f.kind == "file" for f in result.filled):
            page.wait_for_timeout(SETTLE_MS)  # "Continue" can appear only now
        in_dialog = any(f.in_popup for f in read_form(page)) or _is_popup_open(page)
        if resume and (file := _upload_with_button(page, resume, book.full_name, in_dialog)):
            resume = None
            if not _shows_upload(page, *file):
                ask(page, Report(RunState.PAUSED_UNKNOWN_FIELD, note=_UPLOAD_NOT_SEEN))
        if cards < MAX_CARDS and clear_the_way(page):
            cards += 1  # it came late, and its button would be taken for the one of the step
            page.wait_for_timeout(SETTLE_MS)
        questions = _questions(page)
        if can_load and is_loading(page):  # the next step, for example
            can_load = _wait_until_loaded(page)  # some pages are never done
            continue
        if questions != looked_at and not (result.filled or result.left or result.skipped):
            looked_at = questions  # they may have come after the filling
            continue
        has_next = _steady(page, partial(shows_next, in_dialog=in_dialog))
        if not questions and moved_on and not has_next:  # the last step only shows a summary
            if not _review(page, result.filled, ask, book, company):
                break
            continue
        needed = [f for f in result.left if f.required]
        step = _Step(context, page, questions, Typed(page, read_form(page)))
        if needed or not (questions or moved_on):
            report = Report(RunState.PAUSED_UNKNOWN_FIELD, result.filled, needed, step.is_done)
            step.show(ask, report, book, company)
            page = current_page(context)
            if _questions(page) != questions or add_missing_jobs(page, book):
                continue  # an answer revealed more questions, or the user moved on
        can_go_on = bool(questions) or (moved_on and has_next)
        moved_on = can_go_on and _go_to_next_step(page, questions, in_dialog=in_dialog)
        if not moved_on and has_next and cards < MAX_CARDS and clear_the_way(page):
            cards += 1  # it came between the two steps
            moved_on = True
            _wait_for_step(page, questions)
            continue
        if not moved_on and has_next and result.skipped and _questions(page) == questions:
            # The site may want what it did not mark, which costs less than asking the user.
            fill_form(page, book, company, None, everything=True)
            moved_on = _go_to_next_step(page, questions, in_dialog=in_dialog)
        if not moved_on and has_next:
            # The click guard leaves some buttons to the user, such as one that sends a code.
            # Or the site wants an answer that it did not mark as required.
            report = Report(RunState.PAUSED_NEXT_STEP, result.filled, result.left, step.is_done)
            step.show(ask, report, book, company)
            moved_on = step.is_done()
            if report.was_answered and not moved_on:
                continue
        if not moved_on:
            moved_on = _review(page, result.filled, ask, book, company)
        if not moved_on:
            break
    return RunState.PAUSED_REVIEW


def _ask_about(ask: Ask, company: str, page: Page, report: Report) -> None:
    report.company = company
    ask(page, report)


def _wait_report(context: BrowserContext, problem: RunState, *, can_leave: bool) -> Report:
    """Asks the user to clear the way. With `can_leave`, only for a while."""
    if not can_leave:
        return Report(problem, is_done=lambda: _is_free(context))
    until = time.monotonic() + CHECK_PATIENCE_SECONDS
    return Report(
        problem,
        is_done=lambda: _is_free(context) or time.monotonic() >= until,
        note=f"If nobody does it, this job is left out after {CHECK_PATIENCE_SECONDS / 60:.0f} "
        "minutes.",
    )


def _show(ask: Ask, page: Page, report: Report, watch: Watch) -> None:
    """Show a report, until the user is done or the application has ended."""
    is_done = report.is_done
    report.watch = watch
    report.is_done = lambda: watch.look() is not None or is_done()
    ask(page, report)


def _review(page: Page, filled: list[Field], ask: Ask, book: AnswerBook, company: str) -> bool:
    """Let the user check what looks like the last step. Returns whether another one followed.

    Some buttons for the next step cannot be told from others, or appear only later.
    """
    fields = read_form(page)
    before = {f.question for f in fields}

    typed = Typed(page, fields)

    def is_done() -> bool:
        typed.look()
        with contextlib.suppress(Error):  # closed, or between two pages
            shown = set(_questions(page))
            is_new = len(before & shown) * 2 < len(before) or not before
            return is_new and has_form(page) and not find_problem(page)
        return False

    left = unanswered(page)
    report = Report(RunState.PAUSED_REVIEW, filled, left, is_done)
    watch = Watch(page)
    _show(ask, page, report, watch)
    typed.look()
    typed.remember(book, company)
    watch.stop_if_over()
    return report.goes_on


class _Step:
    """One page of an application, while the user works on it."""

    def __init__(
        self, context: BrowserContext, page: Page, questions: list[str], typed: "Typed"
    ) -> None:
        self._context = context
        self._page = page
        self._questions = set(questions)
        self.typed = typed

    def show(self, ask: Ask, report: Report, book: AnswerBook, company: str) -> None:
        """Let the user do their part, and learn from it."""
        asked = [f.question[:60] for f in report.left]
        _LOG.info(
            "the user is asked (%s), %d filled, left: %s", report.state, len(report.filled), asked
        )
        if windows := describe_windows(self._page):
            _LOG.info("the user was asked while a window was open: %s", windows)
        watch = Watch(self._page)
        _show(ask, self._page, report, watch)
        self.typed.look()
        self.typed.remember(book, company)
        watch.stop_if_over()

    def is_done(self) -> bool:
        """Whether the user went on to another page. Remembers what they type until then."""
        self.typed.look()
        try:
            page = current_page(self._context)
            if not self._questions:
                return has_form(page)
            shown = set(_questions(page))
        except Error:  # between two pages
            return False
        if page == self._page and not shown and not find_problem(page):
            return False  # still loading, or the end, which the watch notices
        # Some questions may come and go while the user answers.
        return len(self._questions & shown) * 2 < len(self._questions)


def clear_the_way(page: Page) -> bool:
    """Close cookie notices and other windows that lie over the page. Returns whether any was."""
    with contextlib.suppress(Error):  # some sites load the page again after it
        return _steady(page, close_notices)
    return False


def _steady[T](page: Page, look: Callable[[Page], T]) -> T:
    """Look at a page that may go on to another one by itself, as logins do several times."""
    deadline = time.monotonic() + FORM_WAIT_MS / 1000
    while True:
        try:
            return look(page)
        except Error as error:
            if not _REDRAWN.search(error.message) or time.monotonic() > deadline:
                raise
        page.wait_for_timeout(250)


def _is_free(context: BrowserContext) -> bool:
    with contextlib.suppress(Error):  # between two pages
        page = current_page(context)
        return find_problem(page) is None and bool(read_form(page))
    return False


def is_unreachable(error: Error) -> bool:
    """Whether a site did not answer, in contrast to a window that was closed."""
    return bool(_NOT_REACHED.search(error.message))


def open_company_page(context: BrowserContext, url: str) -> RunState | None:
    """Like `open_page`, but a site that does not answer ends the application."""
    for is_last in (False, True):
        try:
            problem = open_page(context, url)
            wait_until_shown(context)
            page = current_page(context)
            if problem is RunState.PAUSED_BLOCKED:
                ending = steady_ending(page, by_words=True)
                if ending and ending.how is How.BLOCKED:
                    raise ApplicationEndedError(ending)
            elif problem is None:
                if shows_embedded_job(url):
                    _wait_for_board(page)
                ending = lost_job(page, url) or steady_ending(page, by_words=True)
                if ending and ending.how is not How.BROKEN:  # that can be gone after a moment
                    raise ApplicationEndedError(ending)
            return problem
        except Error as error:
            if not is_unreachable(error):
                raise
            if is_last:
                raise ApplicationEndedError(Ending(How.BROKEN, "It does not answer")) from error
        current_page(context).wait_for_timeout(RETRY_MS)
    return None


def _wait_for_board(page: Page) -> None:
    """A script adds the job system to the company's page, once that is shown."""
    deadline = time.monotonic() + FORM_WAIT_MS / 1000
    while not boards(page) and time.monotonic() < deadline:
        page.wait_for_timeout(250)


def go_to_form(context: BrowserContext, title: str = "") -> bool:
    """Follow a company's "Apply now" from its advert to the form, if that is not open yet.

    `title` is the job's, for pages that show several. Returns whether there was a way in.
    """
    pressed: set[tuple[str, str]] = set()  # where, and which button
    for _ in range(MAX_LOOKS):
        wait_until_shown(context)
        page = current_page(context)
        _settle(page)
        _require_https(page.url)
        if pressed:
            clear_the_way(page)
        else:
            with contextlib.suppress(Error):  # some sites load the page again after it
                _steady(page, partial(wait_for_notices, milliseconds=NOTICE_WAIT_MS))
        address = page.url
        ending = page_ending(page, by_words=True)
        if ending and ending.how is not How.BROKEN:
            break  # other jobs on the page may still have their buttons
        done = frozenset(text for where, text in pressed if where == address)
        text = _find_way_in(page, done, title) if len(pressed) < MAX_WAYS_IN else None
        if text:
            pressed.add((address, text))
            _wait_for_change(context, page, address)
        elif current_page(context) == page and page.url == address and not give_location(page):
            break  # and otherwise the page went on by itself
    return bool(pressed)


def _find_way_in(page: Page, pressed: frozenset[str], title: str) -> str | None:
    """Press the button to the form. It can appear late, or the page can load again meanwhile."""
    deadline = time.monotonic() + FORM_WAIT_MS / 1000
    while not find_problem(page) and not _steady(page, has_form):
        text = _steady(page, partial(open_form, pressed=pressed, title=title))
        if text is not None or time.monotonic() > deadline:
            return text
        page.wait_for_timeout(500)
    return None


def wait_until_shown(context: BrowserContext) -> None:
    """Company logins go through several empty pages before they show anything."""
    deadline = time.monotonic() + EMPTY_WAIT_MS / 1000
    while time.monotonic() < deadline:
        page = current_page(context)
        with contextlib.suppress(Error):  # between two pages
            text = page.locator("body").inner_text(timeout=FORM_WAIT_MS).strip()
            if text and not _STILL_LOADING.match(text):
                return
        page.wait_for_timeout(250)


def _wait_for_change(context: BrowserContext, page: Page, address: str) -> None:
    """A form can open in a new tab, on a new page, in a pop-up or further down.

    Some sites show a notice first.
    """
    deadline, is_passed = time.monotonic() + FORM_WAIT_MS / 1000, False
    while time.monotonic() < deadline:
        with contextlib.suppress(Error):  # between two pages
            is_new = current_page(context) != page or page.url != address
            if is_new or page.locator("[role=menuitem]:visible").count() or has_form(page):
                return
            if not is_passed:
                is_passed = pass_notice(page)
        page.wait_for_timeout(250)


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
    return _steady(page, _find_problem)


def _find_problem(page: Page) -> RunState | None:
    if _BLOCKED_TITLE.search(page.title()) or _shows_check(page):
        return RunState.PAUSED_BLOCKED
    address = urlsplit(page.url)
    is_login = address.hostname in LOGIN_HOSTS or _LOGIN_PATH.search(address.path)
    if is_login or _wants_password(page) or _wants_phone_or_code(page) or _offers_logins(page):
        return RunState.PAUSED_LOGIN
    return None


def _shows_check(page: Page) -> bool:
    return any(
        (urlsplit(frame.url).hostname or "").endswith(_CHECK_HOST)
        and frame.frame_element().is_visible()
        for frame in page.frames[1:]
    )


def _wants_password(page: Page) -> bool:
    passwords = page.locator("input[type=password]").element_handles()
    if not any(p.is_visible() for p in passwords):
        return False
    # Some companies show a login only beside the upload that starts an application.
    return not is_application(page)


def _wants_phone_or_code(page: Page) -> bool:
    """Logins without a password. Such a page has little else on it, which is quick to see."""
    if page.locator("input:visible, textarea:visible").count() > MAX_LOGIN_FIELDS:
        return False
    form = read_account_form(page)
    return form is not None and form.kind in _NO_PASSWORD


def _offers_logins(page: Page) -> bool:
    """A page that asks nothing yet, but lets one choose between Google, LinkedIn and an email."""
    if identify_site(page.url) in PORTAL_DOMAINS:
        return False
    if page.locator(_QUESTIONS_SHOWN).count():
        return False
    headings = page.locator("h1:visible, h2:visible, h3:visible, [role=heading]:visible")
    if not any(_LOGIN_HEADING.fullmatch(normalise(text)) for text in headings.all_inner_texts()):
        return False
    return shows_account_link(page, "with_password")


def _questions(page: Page) -> list[str]:
    return [f.question for f in read_form(page)]


def _go_to_next_step(page: Page, questions: list[str], *, in_dialog: bool) -> bool:
    before, was_covered = _text(page), is_loading(page)
    with submissions_blocked(page):
        if not click_next(page, in_dialog=in_dialog):
            return False
        page.wait_for_timeout(SETTLE_MS)
    if not was_covered and is_loading(page):
        _wait_until_loaded(page)
        page.wait_for_timeout(SETTLE_MS)
    now = _questions(page)
    # A message about a wrong answer changes the text too, so that only counts without questions.
    return now != questions or (not now and _text(page) != before)


def _wait_for_step(page: Page, questions: list[str]) -> None:
    """After a card that came between two steps, the next one can take a moment."""
    deadline = time.monotonic() + STEP_WAIT_MS / 1000
    while _questions(page) == questions and time.monotonic() < deadline:
        page.wait_for_timeout(250)


def _wait_until_loaded(page: Page) -> bool:
    """Returns whether the page was done in time."""
    deadline = time.monotonic() + LOADING_WAIT_MS / 1000
    while time.monotonic() < deadline:
        page.wait_for_timeout(250)
        if not is_loading(page):
            return True
    return False


def _text(page: Page) -> str:
    return _steady(page, lambda page: page.locator("body").inner_text())


def _is_popup_open(page: Page) -> bool:
    """LinkedIn's form is always a pop-up, also where it asks nothing."""
    if identify_site(page.url) != "linkedin":
        return False
    popups = page.locator("[role=dialog], [aria-modal=true], dialog").element_handles()
    return any(popup.is_visible() for popup in popups)


def _upload_with_button(
    page: Page, resume: Path, full_name: str, in_dialog: bool
) -> tuple[str, int] | None:
    """The name of the uploaded file, and how often the page showed it before."""
    file = upload_file(resume, full_name)
    count = _text(page).count(file["name"])
    return (file["name"], count) if upload_with_button(page, file, in_dialog=in_dialog) else None


def _shows_upload(page: Page, name: str, count: int) -> bool:
    """Going on before the site has the file would leave an older one selected."""
    deadline = time.monotonic() + UPLOAD_WAIT_MS / 1000
    while time.monotonic() < deadline:
        if _text(page).count(name) > count:
            page.wait_for_timeout(SETTLE_MS)
            return True
        page.wait_for_timeout(250)
    return False


class Typed:
    """What the user types or corrects. `fields` is the form as they got it.

    The form is gone once it was sent, so call `look` often until then.
    """

    def __init__(self, page: Page, fields: list[Field]) -> None:
        self._page = page
        count = Counter(f.question for f in fields)
        self._before = {f.question: f.value for f in fields if count[f.question] == 1}
        self._seen: dict[str, Field] = {}

    def look(self) -> None:
        with contextlib.suppress(Error):  # closed, or between two pages
            every = read_form(self._page, with_locked=True)
            fields = [f for f in every if not f.is_locked]
            count = Counter(f.question for f in fields)
            for f in fields:
                if count[f.question] > 1:  # which of them it was before cannot be told
                    continue
                before = self._before.get(f.question)
                if before is None or f.kind in ("checkbox", "file"):
                    continue
                if f.value and not _is_same_value(before, f.value):
                    if not is_in_list(f, every):  # one of several jobs, or skills for this job
                        self._seen[f.question] = f
                elif f.value:  # the user took a change back
                    self._seen.pop(f.question, None)

    def remember(self, book: AnswerBook, company: str) -> None:
        for f in self._seen.values():
            before = self._before.get(f.question, "")
            is_long = f.kind == "long_text"
            book.remember(f.question, f.value, company, long_text=is_long, instead_of=before)


def _is_same_value(before: str, now: str) -> bool:
    """Sites like to put what was typed in their own form, which is no correction."""
    one, other = (re.sub(r"[\W_]", "", without_accents(text)) for text in (before, now))
    return one == other or (bool(one) and now.casefold().startswith(f"{before.casefold()},"))
