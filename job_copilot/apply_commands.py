"""`--apply` and `--next`: from reading a job to the point where the user submits."""

import contextlib
import sqlite3
import webbrowser
from collections.abc import Callable, Iterator
from contextlib import closing
from enum import Enum, auto
from pathlib import Path

import httpx2
from playwright.sync_api import BrowserContext, Error, Page

from job_copilot.ai.email_writer import write_email
from job_copilot.ai.groq_client import AiError, GroqClient, load_ai_settings
from job_copilot.ai.job_reader import JobReader
from job_copilot.ai.resume_tailor import shows_city, tailor
from job_copilot.automation.assistant import (
    RunState,
    email_instead_of_form,
    fill_open_form,
    open_page,
)
from job_copilot.automation.browser import BrowserError, current_page, open_browser
from job_copilot.automation.form_filler import upload_file
from job_copilot.automation.job_page import JobPageError, is_logged_out, page_address, read_job
from job_copilot.automation.naukri import replace_profile_resume
from job_copilot.browser_commands import ask_user, browser_problem, show_report
from job_copilot.commands import print_requirements, write_resume_pdf
from job_copilot.compiler.latex import LatexError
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
from job_copilot.core.job_url import PORTAL_DOMAINS, identify_site
from job_copilot.core.jobs import JobStatus, JobStore
from job_copilot.core.paths import get_user_data_dir
from job_copilot.core.resume import BASE_RESUME, Contact, load_resume
from job_copilot.core.settings import Config, Profile, filter_hash, load_settings
from job_copilot.core.vault import SessionVault, VaultError, session_key
from job_copilot.core.verifier import JobVerifier
from job_copilot.search_commands import PAUSE_MS, oldest_allowed

_PRESS_APPLY = {
    "linkedin": "Press Easy Apply or Apply in the browser window. That opens a form and sends "
    "nothing yet.\n  Then press Enter here. ",
    "naukri": "Naukri can send your application as soon as you press Apply, with the resume saved "
    "in your\nNaukri profile.\n"
    "When you are ready, press Apply in the browser window and answer Naukri's questions.\n"
    "  Then press Enter here. ",
}
GMAIL_DRAFTS = "https://mail.google.com/mail/#drafts"
_OPEN_FORM = "Open the application form in the browser window.\n  Then press Enter here. "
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
    """Go through the jobs that `--search` found, newest first."""
    return _run(_work_through_list)


def _run(work: Callable[[], Outcome]) -> int:
    if not (get_user_data_dir() / DATABASE_NAME).exists():
        print("No database yet. Run: job-copilot --init")
        return 1
    try:
        return 1 if work() is Outcome.STOPPED else 0
    except Error as error:
        print(browser_problem(error))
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
        print(error)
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
    data_dir = get_user_data_dir()
    config = load_settings(data_dir / "config.json", Config)
    profile = load_settings(data_dir / "profile.json", Profile)
    if load_resume(data_dir).unconfirmed:
        print(CONFIRM_FIRST)
        return Outcome.STOPPED
    found = False
    with closing(open_database(data_dir / DATABASE_NAME)) as conn:
        store = JobStore(conn, config.repost_window_days)

        def waiting(portal: str) -> list[sqlite3.Row]:
            if len(store.started_today(portal)) >= config.max_applications_per_day:
                return []
            rows = store.waiting(filter_hash(config, profile), oldest_allowed(config))
            return [row for row in rows if row["portal"] == portal]

        for portal in config.enabled_portals:
            jobs = waiting(portal)[:MAX_OPENED]
            if not jobs:
                continue
            found = True
            with _browser_for(jobs[0]["url"]) as context:
                for number, job in enumerate(jobs):
                    if number:
                        current_page(context).wait_for_timeout(PAUSE_MS)
                    try:
                        outcome = _apply(context, job["url"], from_list=True)
                    except JobPageError as error:
                        print(f"\n{job['title']}, {job['company']}: {error}")
                        store.set_status(job["id"], JobStatus.FAILED, detail=str(error))
                        continue
                    if outcome is Outcome.STOPPED:
                        return outcome
                    if outcome is Outcome.HANDLED:
                        if not context.pages or not _yes(
                            context, "\nContinue with the next job? Type yes or no: "
                        ):
                            return outcome
                        if not waiting(portal):  # the daily limit may be reached
                            break
                        context.new_page()  # leave the finished application open
    if found:
        print("\nThat is all for this round. Run --next again, or --search for new jobs.")
    else:
        print("No jobs to go through. Run: job-copilot --search")
        print("If you reached today's limit for a site, it continues tomorrow.")
    return Outcome.HANDLED


def _apply(context: BrowserContext, link: str, *, from_list: bool = False) -> Outcome:
    data_dir = get_user_data_dir()
    config = load_settings(data_dir / "config.json", Config)
    profile = load_settings(data_dir / "profile.json", Profile)

    problem = open_page(context, page_address(link))
    if problem is RunState.PAUSED_BLOCKED:
        print("The site is limiting visits or checking for robots. Try again much later.")
        return Outcome.STOPPED
    if problem is RunState.PAUSED_LOGIN or is_logged_out(current_page(context), link):
        print(f"You are not logged in. Run: job-copilot --login {session_key(link)}")
        return Outcome.STOPPED
    job = read_job(current_page(context), link)
    posting = job.posting
    print(f"\n{posting.title}, {posting.company or 'company not shown'}, {posting.location}")

    with (
        closing(open_database(data_dir / DATABASE_NAME)) as conn,
        httpx2.Client(timeout=60) as http,
    ):
        store = JobStore(conn, config.repost_window_days)
        job_id = store.record(posting).job_id
        if _already_handled(context, store, job_id):
            return Outcome.SKIPPED

        started, limit = store.started_today(posting.portal), config.max_applications_per_day
        if posting.portal in PORTAL_DOMAINS and job_id not in started and len(started) >= limit:
            print(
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
            print("PROCEED" if verdict.passed else f"SKIP: {verdict.reason}\n{verdict.detail}")
            for note in verdict.notes:
                print(f"  note: {note}")
            if verdict.reason is Reason.TOO_OLD or (from_list and not verdict.passed):
                return Outcome.SKIPPED
            if not verdict.passed and not _yes(context, "Apply anyway? Type yes or no: "):
                return Outcome.SKIPPED

            needs = verifier.requirements(job_id)
            print_requirements(needs)
            base = load_resume(data_dir)
            if base.unconfirmed:
                print(CONFIRM_FIRST)
                return Outcome.STOPPED
            if from_list:
                question = "\nMake a resume and apply to this job? Type yes, no or stop: "
                answer = ask_user(current_page(context), question).casefold()
                if answer == "no":
                    store.set_status(job_id, JobStatus.SKIPPED_BY_USER)
                    return Outcome.SKIPPED
                if answer not in ("yes", "y"):
                    return Outcome.STOPPED
            resume = tailor(client, base, job.description, needs, posting.title)
            listing = Listing(posting.company, posting.title, posting.location, posting.work_mode)
            city = shows_city(resume.contact.city, needs, listing)
            pdf = write_resume_pdf(resume, posting.company, posting.title, show_city=city)
        finally:
            print(f"AI cost: ${budget.spent_here():.5f}")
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
            if address:
                print(f"\nThis job takes applications by email, at {address}.")
                question = f"Type email to prepare that email. Or:\n{question}"
            by_email = ask_user(current_page(context), question).casefold() == "email"
            # Naukri asks its questions in a chat, which is left to the user.
            on_naukri = identify_site(current_page(context).url) == "naukri"
            if not by_email and not on_naukri and (found := email_instead_of_form(context)):
                address = found
                by_email = _yes(
                    context,
                    f"This page has no form, but takes applications by email, at {address}.\n"
                    "Prepare the email? Type yes or no: ",
                )
            if by_email and address:
                body = write_email(
                    client, resume, job.description, needs, posting.title, posting.company
                )
                _prepare_email(data_dir, resume.contact, address, posting.title, body, pdf)
            elif not on_naukri:
                book = AnswerBook(conn, resume.contact, profile)
                fill_open_form(context, book, show_report, company=posting.company, resume=pdf)
        except (BrowserError, Error, ValueError) as error:
            print(browser_problem(error) if isinstance(error, Error) else error)
        question = (
            "\nDid you send the email? Type yes or no: "
            if by_email
            else "\nDid you submit this application? Submit it now if not, then type yes or no: "
        )
        if _yes(context, question):
            store.set_status(job_id, JobStatus.APPLIED)
            print("Marked as applied.")
        else:
            print(f"Not marked as applied. To continue later: job-copilot --apply {link}")
    return Outcome.HANDLED


def _offer_profile_resume(context: BrowserContext, pdf: Path, full_name: str) -> None:
    question = (
        "\nNaukri sends the resume in your profile. Replace it with the one made for this job?\n"
        "Recruiters will see it in your profile until you change it. Not needed if the button\n"
        'says "Apply on company site". Type yes or no: '
    )
    if not _yes(context, question):
        return
    if name := replace_profile_resume(context, pdf, full_name):
        message = f"Check in the browser window that your profile now shows {name}, uploaded today."
    else:
        message = f"The upload was not found. Add it in the browser window yourself: {pdf}"
    ask_user(current_page(context), f"{message}\n  Then press Enter here. ")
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
    print(f"\nTo: {email['To']}\nSubject: {email['Subject']}\n\n{body}")
    account = None
    try:
        if account := load_gmail_account(data_dir, contact.email):
            save_gmail_draft(account, email)
            print("The email is in your Gmail drafts, with the resume attached. Check and send it.")
            webbrowser.open(GMAIL_DRAFTS)
            return
    except EmailError as error:
        print(error)
    path = save_email_file(data_dir / "emails", email)
    print(f"The email is saved in {path}\nThe resume to attach is {pdf}")
    if not account:
        print("To get it in your Gmail drafts, run: job-copilot --gmail")


def _already_handled(context: BrowserContext, store: JobStore, job_id: int) -> bool:
    status = store.get(job_id)["status"]
    if status == JobStatus.AWAITING_REVIEW and _yes(
        context, "You opened this application earlier. Did you submit it? Type yes or no: "
    ):
        store.set_status(job_id, JobStatus.APPLIED)
        status = JobStatus.APPLIED
    if status == JobStatus.APPLIED:
        print("You already applied to this job.")
    return bool(status == JobStatus.APPLIED)


def _yes(context: BrowserContext, question: str) -> bool:
    page: Page | None = context.pages[-1] if context.pages else None
    try:
        return ask_user(page, question).casefold() in ("yes", "y")
    except (BrowserError, Error):
        # The window was closed while waiting. The answer still matters.
        with contextlib.suppress(EOFError):
            return ask_user(None, f"\n{question.strip()} ").casefold() in ("yes", "y")
        return False
