"""`--apply` and `--next`: from reading a job to the point where the user submits."""

import contextlib
import sqlite3
import webbrowser
from collections.abc import Callable, Iterator
from contextlib import closing
from datetime import UTC, datetime
from enum import Enum, auto
from itertools import groupby
from pathlib import Path

import httpx2
from playwright.sync_api import BrowserContext, Error, Page

from job_copilot.ai.email_writer import write_email
from job_copilot.ai.groq_client import (
    AiError,
    GroqClient,
    InvalidAnswerError,
    load_ai_settings,
)
from job_copilot.ai.job_reader import JobReader
from job_copilot.ai.resume_tailor import shows_city, tailor
from job_copilot.automation.assistant import (
    Ask,
    Report,
    RunState,
    email_instead_of_form,
    fill_open_form,
    find_problem,
    open_page,
)
from job_copilot.automation.browser import BrowserError, current_page, open_browser
from job_copilot.automation.form_filler import upload_file
from job_copilot.automation.job_page import JobPageError, page_address, read_job, stays_logged_out
from job_copilot.automation.job_search import SEARCH_PAGES
from job_copilot.automation.naukri import replace_profile_resume
from job_copilot.browser_commands import (
    browser_problem,
    match_answers,
    show_report,
    user_passed_check,
)
from job_copilot.commands import print_requirements, write_resume_pdf
from job_copilot.compiler.latex import LatexError
from job_copilot.console import YES_NO, ask_user, say
from job_copilot.core.answers import AnswerBook
from job_copilot.core.application_email import (
    EmailError,
    build_email,
    find_application_email,
    load_gmail_account,
    save_email_file,
    save_gmail_draft,
)
from job_copilot.core.budget import AiBudget, DailyBudgetReachedError
from job_copilot.core.database import DATABASE_NAME, open_database
from job_copilot.core.filters import Listing, Reason
from job_copilot.core.job_url import (
    ATS_DOMAINS,
    PORTAL_DOMAINS,
    application_form,
    identify_site,
)
from job_copilot.core.jobs import JobStatus, JobStore
from job_copilot.core.match_score import best_first, match
from job_copilot.core.paths import get_user_data_dir
from job_copilot.core.resume import BASE_RESUME, Contact, load_resume
from job_copilot.core.resume_versions import load_versions
from job_copilot.core.settings import Config, Profile, filter_hash, load_settings
from job_copilot.core.vault import SessionVault, VaultError, session_key
from job_copilot.core.verifier import JobVerifier
from job_copilot.search_commands import PAUSE_MS, oldest_allowed

_PRESS_APPLY = {
    "linkedin": "Press Easy Apply or Apply in the browser window. That opens a form and sends "
    "nothing yet.",
    "indeed": "Press Apply with Indeed or Apply on company site in the browser window. That opens "
    "a form\nand sends nothing yet.",
    "unstop": "Press Quick Apply in the browser window. Read what it shows before you confirm "
    "anything:\nUnstop can take details from your profile there.",
    "ycombinator": "Press Apply in the browser window. You may have to log in once more, and then "
    "write\na short message to the founders.",
    "naukri": "Naukri can send your application as soon as you press Apply, with the resume saved "
    "in your\nNaukri profile.\n"
    "When you are ready, press Apply in the browser window and answer Naukri's questions.",
    **{
        site: f"{name} can send your application as soon as you press Apply, with the resume saved "
        f"in your\n{name} profile. To use the one made for this job, put it in the profile first.\n"
        f"When you are ready, press Apply in the browser window and answer {name}'s questions."
        for site, name in (
            ("hirist", "Hirist"),
            ("instahyre", "Instahyre"),
            ("cutshort", "Cutshort"),
        )
    },
}
# These send the resume in the user's profile and ask their questions in their own way, which is
# left to the user.
_SENDS_PROFILE = ("naukri", "hirist", "instahyre", "cutshort")
GMAIL_DRAFTS = "https://mail.google.com/mail/#drafts"
_OPEN_FORM = "Open the application form in the browser window."
CONFIRM_FIRST = "To apply, first confirm your resume points: job-copilot --confirm-points"
# Jobs opened per portal by one `--next`, so that visits stay few.
MAX_OPENED = 10


class Outcome(Enum):
    HANDLED = auto()  # the user had the chance to submit
    SKIPPED = auto()
    STOPPED = auto()  # nothing more can or should be done now


def apply_to_job(link: str) -> int:
    def work() -> Outcome:
        with _browser_for(link) as context:
            return _apply(context, link)

    return _run(work)


def apply_to_next() -> int:
    """Go through the jobs that `--search` found, best match first."""
    return _run(_work_through_list)


def _run(work: Callable[[], Outcome]) -> int:
    if not (get_user_data_dir() / DATABASE_NAME).exists():
        say("No database yet. Run: job-copilot --init")
        return 1
    try:
        return 1 if work() is Outcome.STOPPED else 0
    except Error as error:
        say(browser_problem(error))
    except (
        AiError,
        BrowserError,
        DailyBudgetReachedError,
        JobPageError,
        LatexError,
        OSError,
        ValueError,
        VaultError,
    ) as error:
        say(error)
    return 1


@contextlib.contextmanager
def _browser_for(link: str) -> Iterator[BrowserContext]:
    """A browser window with the saved login for this link's site."""
    site, key = identify_site(link), session_key(link)
    vault = SessionVault(get_user_data_dir())
    login = vault.load(key)
    if login is None and site in PORTAL_DOMAINS:
        raise BrowserError(f"Log in first. Run: job-copilot --login {site}")
    with open_browser(login) as context:
        yield context
        if login is not None and context.pages:
            # Sites renew their login cookies, so keep the newest ones.
            vault.save(key, dict(context.storage_state()))


def _work_through_list() -> Outcome:
    """The user's priority links in their order, then the jobs from the search."""
    data_dir = get_user_data_dir()
    config = load_settings(data_dir / "config.json", Config)
    profile = load_settings(data_dir / "profile.json", Profile)
    if load_resume(data_dir).unconfirmed:
        say(CONFIRM_FIRST)
        return Outcome.STOPPED
    found = False
    with closing(open_database(data_dir / DATABASE_NAME)) as conn:
        store = JobStore(conn, config.repost_window_days)
        current_hash = filter_hash(config, profile)

        def is_open(portal: str) -> bool:
            """Whether today's limit still allows applications there."""
            started = len(store.started_today(portal))
            return portal not in PORTAL_DOMAINS or started < config.max_applications_per_day

        def is_waiting(link: str) -> bool:
            job_id = store.find(link)
            return job_id is None or store.should_process(job_id, current_hash)

        priority = [link for link in config.priority_urls if _is_link(link) and is_waiting(link)]
        for site, group in groupby(priority, identify_site):
            links = list(group)
            if is_open(site):
                found = True
                say("\nYour priority links come first.")
                if not _go_through(links, store, is_open, is_priority=True):
                    return Outcome.STOPPED

        def best_waiting() -> list[sqlite3.Row]:
            rows = store.waiting(current_hash, oldest_allowed(config))
            rated = best_first(rows, config, profile, datetime.now(UTC))
            return [
                row
                for row, _ in rated
                if row["portal"] in config.enabled_portals or row["portal"] not in PORTAL_DOMAINS
            ]

        # Site by site, so that each needs one window, starting where the best job is.
        for portal in dict.fromkeys(row["portal"] for row in best_waiting()):
            links = [row["url"] for row in best_waiting() if row["portal"] == portal][:MAX_OPENED]
            if links and is_open(portal):
                found = True
                if not _go_through(links, store, is_open):
                    return Outcome.STOPPED
    if found:
        say("\nThat is all for this round. Run --next again, or --search for new jobs.")
    else:
        say("No jobs to go through. Run: job-copilot --search")
        say("If you reached today's limit for a site, it continues tomorrow.")
    return Outcome.HANDLED


def _is_link(text: str) -> bool:
    try:
        identify_site(text)
    except ValueError as error:
        say(f"Skipping a priority link. {error}")
        return False
    return True


def _go_through(
    links: list[str], store: JobStore, is_open: Callable[[str], bool], *, is_priority: bool = False
) -> bool:
    """Work on links of one site. Returns whether to go on with other sites."""
    # Employers on the same system each have their own login, so each gets a window.
    for key in dict.fromkeys(map(session_key, links)):
        group = [link for link in links if session_key(link) == key]
        if not _go_through_window(group, store, is_open, is_priority=is_priority):
            return False
    return True


def _go_through_window(
    links: list[str], store: JobStore, is_open: Callable[[str], bool], *, is_priority: bool
) -> bool:
    with _browser_for(links[0]) as context:
        for number, link in enumerate(links):
            if number:
                search = SEARCH_PAGES.get(identify_site(link))
                factor = search.pause_factor if search else 1
                current_page(context).wait_for_timeout(PAUSE_MS * factor)
            try:
                outcome = _apply(context, link, from_list=True, is_priority=is_priority)
            except (InvalidAnswerError, JobPageError) as error:
                say(f"\n{link}\n{error}")
                if (job_id := store.find(link)) is not None:
                    store.set_status(job_id, JobStatus.FAILED, detail=str(error))
                continue
            if outcome is Outcome.STOPPED:
                return False
            if outcome is Outcome.HANDLED:
                if not context.pages or not _yes(context, "\nContinue with the next job?"):
                    return False
                if not is_open(identify_site(link)):
                    break
                context.new_page()  # leave the finished application open
    return True


def _apply(
    context: BrowserContext, link: str, *, from_list: bool = False, is_priority: bool = False
) -> Outcome:
    data_dir = get_user_data_dir()
    config = load_settings(data_dir / "config.json", Config)
    profile = load_settings(data_dir / "profile.json", Profile)

    problem = open_page(context, page_address(link))
    if problem is RunState.PAUSED_BLOCKED and not user_passed_check(context):
        say("The site is limiting visits or checking for robots. Try again much later.")
        return Outcome.STOPPED
    if problem is RunState.PAUSED_LOGIN or stays_logged_out(current_page(context), link):
        say(f"You are not logged in. Run: job-copilot --login {session_key(link)}")
        return Outcome.STOPPED
    job = read_job(current_page(context), link)
    posting = job.posting
    say(f"\n{posting.title}, {posting.company or 'company not shown'}, {posting.location}")

    with (
        closing(open_database(data_dir / DATABASE_NAME)) as conn,
        httpx2.Client(timeout=60) as http,
    ):
        store = JobStore(conn, config.repost_window_days)
        job_id = store.record(posting).job_id
        if _already_handled(context, store, job_id, from_list=from_list):
            return Outcome.SKIPPED

        started, limit = store.started_today(posting.portal), config.max_applications_per_day
        if posting.portal in PORTAL_DOMAINS and job_id not in started and len(started) >= limit:
            say(
                f"You already started {len(started)} application(s) on {posting.portal} today. "
                "Continue tomorrow, so your account stays safe."
            )
            return Outcome.STOPPED

        budget = AiBudget(conn, config.daily_ai_budget_usd)
        settings = load_ai_settings(data_dir)
        client = GroqClient(settings, budget, http)
        verifier = JobVerifier(conn, config, profile, JobReader(client))
        try:
            verdict = verifier.verify(job_id, job.description)
            say("PROCEED" if verdict.passed else f"SKIP: {verdict.reason}\n{verdict.detail}")
            for note in verdict.notes:
                say(f"  note: {note}")
            if verdict.passed:
                fit = match(store.get(job_id), config, profile, datetime.now(UTC))
                say(f"Match: {fit}. {' '.join(fit.reasons)}")
            asks_anyway = not from_list or is_priority
            if verdict.reason is Reason.TOO_OLD or (not verdict.passed and not asks_anyway):
                return Outcome.SKIPPED
            if not verdict.passed and not _yes(context, "Apply anyway?"):
                return Outcome.SKIPPED

            needs = verifier.requirements(job_id)
            print_requirements(needs)
            base = load_resume(data_dir)
            if base.unconfirmed:
                say(CONFIRM_FIRST)
                return Outcome.STOPPED
            if from_list:
                question = "\nMake a resume and apply to this job?"
                answer = ask_user(current_page(context), question, ("yes", "no", "stop")).casefold()
                if answer == "no":
                    store.set_status(job_id, JobStatus.SKIPPED_BY_USER)
                    return Outcome.SKIPPED
                if answer not in ("yes", "y"):
                    return Outcome.STOPPED
            versions = load_versions(data_dir)
            resume = tailor(client, base, versions, posting.title, job.description)
            listing = Listing(posting.company, posting.title, posting.location, posting.work_mode)
            city = shows_city(resume.contact.city, needs, listing)
            pdf = write_resume_pdf(resume, posting.company, posting.title, show_city=city)
        finally:
            say(f"AI cost: ${budget.spent_here():.5f}")
        content = resume.model_dump_json()
        store.add_resume(job_id, BASE_RESUME.name, content, str(pdf), settings.tailor_model)

        # From here on the user may submit at any moment, so never lose track of the job.
        store.set_status(job_id, JobStatus.AWAITING_REVIEW)
        by_email = False
        try:
            address = find_application_email(job.description)
            if posting.portal == "naukri":
                _offer_profile_resume(context, pdf, resume.contact.name)
            question = _PRESS_APPLY.get(posting.portal, _OPEN_FORM)
            choices: tuple[str, ...] = ()
            if address:
                choices = ("email", "form")
                question = (
                    f"\nThis job takes applications by email, at {address}.\n"
                    f"Choose email to have it prepared, or use the form: {question}"
                )
            form = application_form(link)
            if form and not address:
                if form != link:
                    open_page(context, form)
            else:
                by_email = ask_user(current_page(context), question, choices).casefold() == "email"
            on_portal = identify_site(current_page(context).url) in _SENDS_PROFILE
            if not by_email and not on_portal and (found := email_instead_of_form(context)):
                address = found
                by_email = _yes(
                    context,
                    f"This page has no form, but takes applications by email, at {address}.\n"
                    "Prepare the email?",
                )
            if by_email and address:
                body = write_email(
                    client, resume, job.description, needs, posting.title, posting.company
                )
                _prepare_email(data_dir, resume.contact, address, posting.title, body, pdf)
            elif not on_portal:
                book = AnswerBook(conn, resume.contact, profile, match_answers(client))
                report = _login_keeping_report(context, SessionVault(data_dir))
                fill_open_form(context, book, report, company=posting.company, resume=pdf)
        except (BrowserError, Error, ValueError) as error:
            say(browser_problem(error) if isinstance(error, Error) else error)
        question = (
            "\nDid you send the email?"
            if by_email
            else "\nDid you submit this application? Submit it now if not, then answer."
        )
        if _yes(context, question):
            store.set_status(job_id, JobStatus.APPLIED)
            say("Marked as applied.")
        else:
            say(f"Not marked as applied. To continue later: job-copilot --apply {link}")
    return Outcome.HANDLED


def _login_keeping_report(context: BrowserContext, vault: SessionVault) -> Ask:
    """Like `show_report`, but keeps a login the user just did at an employer for the next time."""

    def report(page: Page, shown: Report) -> None:
        show_report(page, shown)
        if shown.state is not RunState.PAUSED_LOGIN:
            return
        page = current_page(context)
        if find_problem(page) is None and identify_site(page.url) in ATS_DOMAINS:
            try:
                vault.save(session_key(page.url), dict(context.storage_state()))
            except (OSError, VaultError) as error:
                say(f"Your login could not be saved. {error}")

    return report


def _offer_profile_resume(context: BrowserContext, pdf: Path, full_name: str) -> None:
    question = (
        "\nNaukri sends the resume in your profile. Replace it with the one made for this job?\n"
        "Recruiters will see it in your profile until you change it. Not needed if the button\n"
        'says "Apply on company site".'
    )
    if not _yes(context, question):
        return
    if name := replace_profile_resume(context, pdf, full_name):
        message = f"Check in the browser window that your profile now shows {name}, uploaded today."
    else:
        message = f"The upload was not found. Add it in the browser window yourself: {pdf}"
    ask_user(current_page(context), message)
    current_page(context).close()


def _prepare_email(
    data_dir: Path, contact: Contact, to: str, title: str, body: str, pdf: Path
) -> None:
    """Put the finished email where the user can check and send it. Never sends."""
    attachment = upload_file(pdf, contact.name)
    email = build_email(
        sender=contact.email,
        name=contact.name,
        to=to,
        subject=f"Application for {title} - {contact.name}",
        body=body,
        resume=attachment["buffer"],
        file_name=attachment["name"],
    )
    say(f"\nTo: {email['To']}\nSubject: {email['Subject']}\n\n{body}")
    account = None
    try:
        if account := load_gmail_account(data_dir, contact.email):
            save_gmail_draft(account, email)
            say("The email is in your Gmail drafts, with the resume attached. Check and send it.")
            webbrowser.open(GMAIL_DRAFTS)
            return
    except EmailError as error:
        say(error)
    path = save_email_file(data_dir / "emails", email)
    say(f"The email is saved in {path}\nThe resume to attach is {pdf}")
    if not account:
        say("To get it in your Gmail drafts, run: job-copilot --gmail")


def _already_handled(
    context: BrowserContext, store: JobStore, job_id: int, *, from_list: bool
) -> bool:
    status = store.get(job_id)["status"]
    if status == JobStatus.AWAITING_REVIEW and _yes(
        context, "You opened this application earlier. Did you submit it?"
    ):
        store.set_status(job_id, JobStatus.APPLIED)
        status = JobStatus.APPLIED
    if status == JobStatus.SKIPPED_BY_USER and from_list:
        say("You skipped this job earlier.")  # found on another site
        return True
    if status == JobStatus.APPLIED:
        say("You already applied to this job.")
    return bool(status == JobStatus.APPLIED)


def _yes(context: BrowserContext, question: str) -> bool:
    page: Page | None = context.pages[-1] if context.pages else None
    try:
        return ask_user(page, question, YES_NO).casefold() in ("yes", "y")
    except (BrowserError, Error):
        # The window was closed while waiting. The answer still matters.
        return ask_user(None, question, YES_NO).casefold() in ("yes", "y")
