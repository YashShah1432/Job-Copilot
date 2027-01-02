"""Command-line options that open the visible browser, or prepare a resume for it."""

import contextlib
import sqlite3
import time
from collections.abc import Sequence
from contextlib import closing
from pathlib import Path
from urllib.parse import urlsplit

import httpx2
from playwright.sync_api import BrowserContext, Error, Page

from job_copilot.ai.answer_matcher import AnswerMatcher
from job_copilot.ai.answer_reasoner import AnswerReasoner
from job_copilot.ai.client import AiClient, AiError, load_ai_settings
from job_copilot.automation.account_page import AccountPage, read_account_form
from job_copilot.automation.assistant import Report, RunState, assist, find_problem
from job_copilot.automation.browser import (
    BrowserError,
    WindowClosedError,
    current_page,
    open_browser,
)
from job_copilot.automation.ending import ApplicationEndedError, How, describe
from job_copilot.automation.job_page import needs_login
from job_copilot.automation.open_fields import OpenFields, open_fields
from job_copilot.console import ANSWERED, YES_NO, ask_user, call_user, console, say, tell_phone
from job_copilot.core.answers import AnswerBook, Known, Unknown
from job_copilot.core.budget import AiBudget, DailyBudgetReachedError
from job_copilot.core.database import DATABASE_NAME, open_database
from job_copilot.core.job_url import PORTAL_DOMAINS, employer_host, identify_site
from job_copilot.core.paths import get_user_data_dir
from job_copilot.core.phone_messages import Kind
from job_copilot.core.resume import BASE_RESUME, Resume, load_resume, save_resume
from job_copilot.core.resume_versions import VERSIONS, load_versions, save_versions
from job_copilot.core.settings import Config, Profile, load_settings
from job_copilot.core.skills import SkillChoice
from job_copilot.core.vault import SessionVault, VaultError, session_key
from job_copilot.sign_in_commands import is_login_saved, log_in_by_itself, saved_sign_in

DRAFT_PREFIX = "DRAFT_"
PORTAL_LOGINS = {
    "linkedin": "https://www.linkedin.com/login",
    "naukri": "https://www.naukri.com/nlogin/login",
    "hirist": "https://www.hirist.com/",
    "instahyre": "https://www.instahyre.com/login/",
    "cutshort": "https://cutshort.io/",
}
# Here the user has to say when they are logged in.
OTHER_LOGINS = {
    "weekday": "https://jobs.weekday.works/",
    "wellfound": "https://wellfound.com/login",
    "indeed": "https://secure.indeed.com/auth",
    "glassdoor": "https://www.glassdoor.co.in/profile/login_input.htm",
    "foundit": "https://www.foundit.in/rio/login",
    "internshala": "https://internshala.com/login/user",
    "unstop": "https://unstop.com/auth/login",
    "ycombinator": "https://account.ycombinator.com/?continue=https%3A%2F%2Fwww.workatastartup.com%2F",
}
PRACTICE_FORM = Path(__file__).parent / "templates" / "practice_form.html"
# Answered by JobCopilot itself, so no request leaves the computer.
PRACTICE_URL = "https://practice.localhost/"
HTML = "text/html; charset=utf-8"
LOGIN_WAIT_SECONDS = 600
LOGIN_SETTLE_SECONDS = 4
# A page stays open this long before a check for robots counts as passed.
FREE_SECONDS = 2.0
CHECK_PATIENCE_SECONDS = 180.0  # until a site whose check nobody does is left for later
GO_ON = "go on"  # the answer when the user went to the next step instead of giving one

_ADVICE = {
    RunState.PAUSED_LOGIN: "This site needs you to log in, or to create an account first. "
    "Do that in the browser window.",
    RunState.PAUSED_BLOCKED: "The site is checking for robots or limiting visits. "
    "Deal with it in the browser window, if you can.",
    RunState.PAUSED_UNKNOWN_FIELD: "Your answers are needed in the browser window.",
    RunState.PAUSED_NEXT_STEP: "Check this page and press the button for the next step yourself. "
    "JobCopilot goes on by itself.",
    RunState.PAUSED_REVIEW: "Check every answer in the browser window. Do not submit yet.",
}


_LOGIN_ADVICE = {
    AccountPage.PHONE: "This site only lets people in with a phone number. Enter your number and "
    "the code it sends you in the browser window. JobCopilot waits for you.",
    AccountPage.SEND_CODE: "This site wants to send you a code. Press its button in the browser "
    "window and enter the code. JobCopilot waits for you.",
    AccountPage.CODE: "This site wants a code that JobCopilot could not read, for example one sent "
    "to your phone. Enter it in the browser window. JobCopilot waits for you.",
}


# What a pause is about, for the phone.
_KINDS = {
    RunState.PAUSED_LOGIN: Kind.LOGIN,
    RunState.PAUSED_BLOCKED: Kind.LOGIN,
    RunState.PAUSED_REVIEW: Kind.APPLICATION,
}
_NAMES = {"linkedin": "LinkedIn", "ycombinator": "Y Combinator"}


def wait_for_enter(
    page: Page, message: str, *, urgent: bool = False, kind: Kind = Kind.APPLICATION, job: str = ""
) -> None:
    ask_user(page, message, urgent=urgent, kind=kind, job=job)


def site_name(site: str) -> str:
    return _NAMES.get(site, site.capitalize() if site in PORTAL_DOMAINS else site)


def tell_login_needed(site: str) -> None:
    """For the phone, when a run has to leave out a site whose login has ended."""
    text = "Its jobs are left out until you log in again, on the Accounts page on your laptop."
    title = f"Log in to {site_name(site)}"
    tell_phone(Kind.LOGIN, title, text, "accounts", tag=f"login {site}", if_unused=True)


def tell_limit_reached(text: str) -> None:
    tell_phone(Kind.LIMIT, "Today's AI limit is reached", text, "costs", tag="limit")


def login_advice(page: Page) -> str:
    """What the user has to do at a login that JobCopilot could not get past."""
    form = None
    with contextlib.suppress(Error):  # between two pages
        form = read_account_form(page)
    return _LOGIN_ADVICE.get(
        form.kind if form else AccountPage.LOG_IN, _ADVICE[RunState.PAUSED_LOGIN]
    )


def ask_about_check(context: BrowserContext) -> str:
    """Let the user do a site's check for robots themselves.

    Returns "continue" once the way is free, "skip" to leave the site for later, or "stop".
    """
    question = (
        "\nThe site is checking for robots or limiting visits. If the browser window shows a\n"
        "check, do it there, and JobCopilot goes on by itself. Otherwise it leaves this site for\n"
        f"later after {CHECK_PATIENCE_SECONDS / 60:.0f} minutes."
    )
    free_since: float | None = None
    asked_at = time.monotonic()

    def is_free() -> str | None:
        """Whether the site let us in, and not only shows an empty page in between."""
        nonlocal free_since
        try:
            page = current_page(context)
            is_blocked = find_problem(page) is RunState.PAUSED_BLOCKED
            is_ready = page.evaluate("document.readyState === 'complete' && !!document.body")
        except Error:  # between two pages
            is_blocked, is_ready = True, False
        if is_blocked or not is_ready:
            free_since = None
        elif free_since is None:
            free_since = time.monotonic()
        is_steady = free_since is not None and time.monotonic() - free_since >= FREE_SECONDS
        if is_steady:
            return "continue"
        is_over = free_since is None and time.monotonic() - asked_at >= CHECK_PATIENCE_SECONDS
        return "skip" if is_over else None

    choices = ("continue", "skip", "stop")
    page = current_page(context)
    site = urlsplit(page.url).hostname or ""
    answer = ask_user(
        page, question, choices, is_free, urgent=True, kind=Kind.LOGIN, job=site
    ).casefold()
    if answer == "continue" and find_problem(current_page(context)) is RunState.PAUSED_BLOCKED:
        return "skip"
    return answer if answer in choices else "stop"


def log_in(site: str) -> int:
    try:
        with open_browser() as context:
            return 0 if let_user_log_in(context, site) else 1
    except (BrowserError, VaultError, OSError, ValueError) as error:
        say(error)
        return 1
    except Error as error:
        say(browser_problem(error))
        return 1


def let_user_log_in(context: BrowserContext, site: str, *, may_ask: bool = True) -> bool:
    """Log in with the user's saved login, or let them do it by hand. Then save the session."""
    url = login_page(site)
    key = session_key(url)
    page = context.new_page()
    page.goto(url, wait_until="domcontentloaded")
    if not log_in_by_itself(context, url) and not (may_ask and _logs_in_by_hand(context, site)):
        return False
    SessionVault(get_user_data_dir()).save(key, dict(context.storage_state()))
    say(f"Login saved for {key}, encrypted for this Windows user.")
    return True


def logs_in_by_itself(context: BrowserContext, link: str) -> bool:
    """Renew a login that has ended while nobody is there to ask."""
    site = identify_site(link)
    return (
        site in PORTAL_DOMAINS
        and is_login_saved()
        and let_user_log_in(context, site, may_ask=False)
    )


def _logs_in_by_hand(context: BrowserContext, site: str) -> bool:
    page, url = current_page(context), login_page(site)
    by_email = "Log in in the browser window with your email, not with Google."
    advice = login_advice(page)
    say(advice if advice in _LOGIN_ADVICE.values() else by_email)
    if site not in PORTAL_LOGINS:
        text = "Continue here once you see that you are logged in."
        wait_for_enter(page, text, urgent=True, kind=Kind.LOGIN, job=site_name(site))
        if needs_login(current_page(context), url):
            say("The page still asks you to log in, so nothing was saved. Try again.")
            return False
        return True
    call_user(page, f"Log in to {site} in the browser window.")
    title = f"Log in to {site_name(site)}"
    text = "JobCopilot waits 10 minutes for you, in the browser window on your laptop."
    tell_phone(Kind.LOGIN, title, text, tag=f"login {site}", if_unused=True)
    if not _wait_for_login(context, url):
        say("You did not log in within 10 minutes, so nothing was saved. Try again.")
        return False
    return True


def wants_to_log_in(page: Page | None, site: str) -> bool:
    question = (
        f"\nJobCopilot has no login for {site} that works. Log in now?\n"
        "The login page opens in the browser window, and JobCopilot goes on once you are in."
    )
    answer = ask_user(page, question, YES_NO, kind=Kind.LOGIN, job=site_name(site))
    return answer.casefold() in ("yes", "y")


def _wait_for_login(context: BrowserContext, url: str) -> bool:
    """Wait until the site has shown a logged-in page for a few seconds."""
    deadline = time.monotonic() + LOGIN_WAIT_SECONDS
    since: float | None = None
    while time.monotonic() < deadline:
        console().check()
        page = current_page(context)
        page.wait_for_timeout(500)
        try:
            inside = session_key(page.url) == session_key(url) and not needs_login(page, url)
        except (Error, ValueError):  # between two pages
            inside = False
        since = (since or time.monotonic()) if inside else None
        if since and time.monotonic() - since >= LOGIN_SETTLE_SECONDS:
            return True
    return False


def fill_application(url: str, resume_file: str | None, company: str) -> int:
    """Open an application, fill in what is known and leave the submitting to the user."""
    data_dir = get_user_data_dir()
    resume_pdf = Path(resume_file).resolve() if resume_file else None
    if resume_pdf and resume_pdf.name.startswith(DRAFT_PREFIX):
        say("This resume is a draft. Run: job-copilot --confirm-points, then make it again.")
        return 1
    if resume_pdf and not resume_pdf.is_file():
        say(f"No such file: {resume_pdf}")
        return 1
    if not (data_dir / DATABASE_NAME).exists():
        say("No database yet. Run: job-copilot --init")
        return 1

    try:
        resume = load_resume(data_dir)
        profile = load_settings(data_dir / "profile.json", Profile)
        config = load_settings(data_dir / "config.json", Config)
        vault, key = SessionVault(data_dir), session_key(url)
        login = vault.load(key)
        with (
            closing(open_database(data_dir / DATABASE_NAME)) as conn,
            httpx2.Client(timeout=60) as http,
            open_browser(login) as context,
        ):
            client = None
            with contextlib.suppress(AiError):  # works without a key, but only word for word
                budget = AiBudget(conn, config.daily_ai_budget_usd, on_reached=tell_limit_reached)
                client = AiClient(load_ai_settings(data_dir), budget, http, tell=say)
            book = answer_book(conn, resume, profile, config, client)
            company = company or company_from_url(url)
            state = assist(
                context,
                url,
                book,
                show_report,
                company=company,
                resume=resume_pdf,
                sign_in=saved_sign_in(context, conn, data_dir, book, company) or (lambda _: False),
                on_login=lambda: vault.save(key, dict(context.storage_state())),
            )
            if state is not RunState.PAUSED_REVIEW:
                say(f"Stopped: {state}. Nothing was submitted.")
                return 1
            if login:
                # Sites renew their login cookies, so keep the newest ones.
                vault.save(key, dict(context.storage_state()))
            wait_for_enter(
                current_page(context),
                "Your answers are remembered. Submit in the browser window when you are ready.",
            )
    except ApplicationEndedError as over:
        say(describe(over.ending))
        return 0 if over.ending.how is How.SENT else 1
    except (BrowserError, VaultError, OSError, ValueError) as error:
        say(error)
        return 1
    except Error as error:
        say(browser_problem(error))
        return 1
    say("Done. JobCopilot did not submit anything itself.")
    return 0


def answer_book(
    conn: sqlite3.Connection,
    resume: Resume,
    profile: Profile,
    config: Config,
    client: AiClient | None,
    skills: Sequence[SkillChoice] = (),
) -> AnswerBook:
    """What answers the questions of a form. `skills` are those to enter for the job.

    Without the AI, more questions are left to the user.
    """
    if client is None:
        return AnswerBook(conn, resume.contact, profile, resume=resume, skills=skills, tell=say)
    matcher, reasoner = AnswerMatcher(client), AnswerReasoner(client)

    def match(new: list[str], saved: list[str]) -> dict[str, str]:
        try:
            return matcher(new, saved)
        except (AiError, DailyBudgetReachedError) as error:
            say(f"Saved answers were only compared word for word. {error}")
            return {}

    def work_out(questions: list[Unknown], known: list[Known]) -> dict[str, str]:
        try:
            return reasoner(questions, known)
        except (AiError, DailyBudgetReachedError) as error:
            say(f"No further answers were worked out. {error}")
            return {}

    wishes = {
        "Cities the applicant would like to work in": ", ".join(config.preferred_locations),
        "Ways of working that suit the applicant": ", ".join(config.work_modes),
    }
    return AnswerBook(conn, resume.contact, profile, match, resume, work_out, wishes, skills, say)


def practise(resume_file: str | None) -> int:
    """Fill the practice form. Nothing leaves the computer and no answers are remembered."""
    data_dir = get_user_data_dir()
    if not (data_dir / DATABASE_NAME).exists():
        say("No database yet. Run: job-copilot --init")
        return 1
    pdfs = (data_dir / "tailored_resumes").glob("*.pdf")
    newest = max(pdfs, key=lambda path: path.stat().st_mtime, default=None)
    try:
        contact = load_resume(data_dir).contact
        profile = load_settings(data_dir / "profile.json", Profile)
        with (
            closing(open_database(data_dir / DATABASE_NAME)) as saved,
            closing(sqlite3.connect(":memory:")) as copy,
            open_browser() as context,
        ):
            saved.backup(copy)
            copy.row_factory = sqlite3.Row
            form = PRACTICE_FORM.read_text(encoding="utf-8")
            context.route(PRACTICE_URL, lambda route: route.fulfill(body=form, content_type=HTML))
            book = AnswerBook(copy, contact, profile)
            resume = Path(resume_file).resolve() if resume_file else newest
            with contextlib.suppress(ApplicationEndedError):  # sent before the last step
                assist(context, PRACTICE_URL, book, show_report, resume=resume)
                wait_for_enter(current_page(context), "Now submit it yourself, to see how it ends.")
    except (BrowserError, OSError, ValueError) as error:
        say(error)
        return 1
    except Error as error:
        say(browser_problem(error))
        return 1
    say("Practice finished. Nothing was sent.")
    return 0


def confirm_points() -> int:
    """Ask the user whether the resume texts drafted for them are true."""
    data_dir = get_user_data_dir()
    try:
        resume = load_resume(data_dir)
        for job in resume.unconfirmed:
            say(f"\n{job.role}, {job.company}")
            for bullet in job.bullets:
                say(f"  - {bullet}")
            if input("Is every point true? Type yes or no: ").strip().casefold() == "yes":
                job.confirmed = True
                save_resume(data_dir, resume)
            else:
                say(f"Not confirmed. Correct it in {data_dir / BASE_RESUME}")
        versions = load_versions(data_dir)
        if new := versions.unconfirmed:
            say("\nOther wordings, projects and skills, used when they suit a job")
            for text in new:
                say(f"  - {text}")
            if input("Is all of this true? Type yes or no: ").strip().casefold() == "yes":
                save_versions(data_dir, versions, confirm=True)
            else:
                say(f"Not used until you confirm it. Correct it in {data_dir / VERSIONS}")
    except (EOFError, OSError, ValueError) as error:
        say(error)
        return 1
    if resume.unconfirmed or load_versions(data_dir).unconfirmed:
        return 1
    say("\nEverything is confirmed. New resumes use it.")
    return 0


def login_page(site: str) -> str:
    """Where to log in, from a portal name, an address such as acme.keka.com, or a link."""
    if known := (PORTAL_LOGINS | OTHER_LOGINS).get(site):
        return known
    if site in PORTAL_DOMAINS:
        return f"https://www.{PORTAL_DOMAINS[site][0]}"
    return site if "://" in site else f"https://{site}"


def company_from_url(url: str) -> str:
    """The employer's name in links such as jobs.lever.co/acme/..., or the site's address."""
    first = urlsplit(url).path.strip("/").split("/")[0]
    shared = identify_site(url) in ("greenhouse", "lever", "ashby")
    return first if shared and first else employer_host(url)


def show_report(page: Page, report: Report) -> None:
    describe_report(report)
    fields = None
    if report.state is RunState.PAUSED_REVIEW:
        fields = open_fields([(page, "")])
    elif report.left:
        fields = OpenFields(page, report.left)
    answer = ask_user(
        page,
        login_advice(page) if report.state is RunState.PAUSED_LOGIN else _ADVICE[report.state],
        (),
        lambda: GO_ON if report.is_done() else None,
        urgent=report.state in (RunState.PAUSED_BLOCKED, RunState.PAUSED_LOGIN),
        kind=_KINDS.get(report.state, Kind.QUESTION),
        job=report.company,
        fields=fields,
    )
    report.goes_on = answer == GO_ON
    report.was_answered = answer == ANSWERED


def describe_report(report: Report) -> None:
    say(f"\n{report.state}")
    if report.filled:
        say("  filled in: " + ", ".join(f.question for f in report.filled))
    if unsure := [f.to_check for f in report.filled if f.to_check]:
        say("  please check these, which come from your earlier answers:")
        for text in unsure:
            say(f"    {text}")
    for field in report.left:
        required = " (required)" if field.required else ""
        say(f"  left for you{required}: {field.question or 'a field without a label'}")
    if report.note:
        say(f"  {report.note}")
    elif report.state is RunState.PAUSED_UNKNOWN_FIELD and not report.left:
        say("  No form found. Open the application form in the browser window.")


def browser_problem(error: Error) -> str:
    if "closed" in error.message:
        return str(WindowClosedError())
    return f"The browser reported a problem: {error.message.splitlines()[0]}"
