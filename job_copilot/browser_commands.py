"""Command-line options that open the visible browser, or prepare a resume for it."""

import contextlib
import threading
from contextlib import closing
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import Error, Page

from job_copilot.automation.assistant import Report, RunState, assist
from job_copilot.automation.browser import (
    BrowserError,
    WindowClosedError,
    current_page,
    open_browser,
)
from job_copilot.automation.job_page import is_logged_out
from job_copilot.core.answers import AnswerBook
from job_copilot.core.database import DATABASE_NAME, open_database
from job_copilot.core.job_url import PORTAL_DOMAINS, employer_host, identify_site
from job_copilot.core.paths import get_user_data_dir
from job_copilot.core.resume import load_resume, save_resume
from job_copilot.core.settings import Profile, load_settings
from job_copilot.core.vault import SessionVault, VaultError, session_key

DRAFT_PREFIX = "DRAFT_"

_ADVICE = {
    RunState.PAUSED_LOGIN: "This site needs you to log in. Log in in the browser window.",
    RunState.PAUSED_BLOCKED: "The site is checking for robots or limiting visits. "
    "Deal with it in the browser window, if you can.",
    RunState.PAUSED_UNKNOWN_FIELD: "Your answers are needed in the browser window.",
    RunState.PAUSED_REVIEW: "Check every answer in the browser window. Do not submit yet.",
}


def wait_for_enter(page: Page, message: str) -> None:
    ask_user(page, f"{message}\n  Then press Enter here. ")


def ask_user(page: Page | None, question: str) -> str:
    """Ask in the terminal while keeping the browser responsive. `page` is None if it is closed."""
    reply = ""

    def read() -> None:
        nonlocal reply
        with contextlib.suppress(EOFError):
            reply = input().strip()

    print(question, end="", flush=True)
    if page is None:
        read()
        return reply
    waiting = threading.Thread(target=read, daemon=True)
    waiting.start()
    while waiting.is_alive():
        # Ends the wait with an error if the user closes the window.
        current_page(page.context).wait_for_timeout(200)
    return reply


def log_in(site: str) -> int:
    """Let the user log in by hand, then save the login in encrypted form."""
    url = login_page(site)
    try:
        key = session_key(url)
        with open_browser() as context:
            page = context.new_page()
            page.goto(url, wait_until="domcontentloaded")
            wait_for_enter(page, "Log in in the browser window, with your email and password.")
            if is_logged_out(current_page(context), url):
                print("You do not seem to be logged in yet, so nothing was saved. Try again.")
                return 1
            SessionVault(get_user_data_dir()).save(key, dict(context.storage_state()))
    except (BrowserError, VaultError, OSError, ValueError) as error:
        print(error)
        return 1
    except Error as error:
        print(browser_problem(error))
        return 1
    print(f"Login saved for {key}, encrypted for this Windows user.")
    return 0


def fill_application(url: str, resume_file: str | None, company: str) -> int:
    """Open an application, fill in what is known and leave the submitting to the user."""
    data_dir = get_user_data_dir()
    resume_pdf = Path(resume_file).resolve() if resume_file else None
    if resume_pdf and resume_pdf.name.startswith(DRAFT_PREFIX):
        print("This resume is a draft. Run: job-copilot --confirm-points, then make it again.")
        return 1
    if resume_pdf and not resume_pdf.is_file():
        print(f"No such file: {resume_pdf}")
        return 1
    if not (data_dir / DATABASE_NAME).exists():
        print("No database yet. Run: job-copilot --init")
        return 1

    try:
        contact = load_resume(data_dir).contact
        profile = load_settings(data_dir / "profile.json", Profile)
        vault, key = SessionVault(data_dir), session_key(url)
        login = vault.load(key)
        with (
            closing(open_database(data_dir / DATABASE_NAME)) as conn,
            open_browser(login) as context,
        ):
            state = assist(
                context,
                url,
                AnswerBook(conn, contact, profile),
                show_report,
                company=company or company_from_url(url),
                resume=resume_pdf,
                on_login=lambda: vault.save(key, dict(context.storage_state())),
            )
            if state is not RunState.PAUSED_REVIEW:
                print(f"Stopped: {state}. Nothing was submitted.")
                return 1
            if login:
                # Sites renew their login cookies, so keep the newest ones.
                vault.save(key, dict(context.storage_state()))
            wait_for_enter(
                current_page(context),
                "Your answers are remembered. Submit in the browser window when you are ready.",
            )
    except (BrowserError, VaultError, OSError, ValueError) as error:
        print(error)
        return 1
    except Error as error:
        print(browser_problem(error))
        return 1
    print("Done. JobCopilot did not submit anything itself.")
    return 0


def confirm_points() -> int:
    """Ask the user whether the resume points drafted for them are true."""
    data_dir = get_user_data_dir()
    try:
        resume = load_resume(data_dir)
        for job in resume.unconfirmed:
            print(f"\n{job.role}, {job.company}")
            for bullet in job.bullets:
                print(f"  - {bullet}")
            if input("Is every point true? Type yes or no: ").strip().casefold() == "yes":
                job.confirmed = True
                save_resume(data_dir, resume)
            else:
                print(f"Not confirmed. Correct it in {data_dir / 'base_resumes' / 'main.json'}")
    except (EOFError, OSError, ValueError) as error:
        print(error)
        return 1
    if resume.unconfirmed:
        return 1
    print("\nEvery point is confirmed. New resumes are no longer marked as drafts.")
    return 0


def login_page(site: str) -> str:
    """Where to log in, from a portal name, an address such as acme.keka.com, or a link."""
    if site in PORTAL_DOMAINS:
        return f"https://www.{PORTAL_DOMAINS[site][0]}"
    return site if "://" in site else f"https://{site}"


def company_from_url(url: str) -> str:
    """The employer's name in links such as jobs.lever.co/acme/..., or the site's address."""
    first = urlsplit(url).path.strip("/").split("/")[0]
    shared = identify_site(url) in ("greenhouse", "lever", "ashby")
    return first if shared and first else employer_host(url)


def show_report(page: Page, report: Report) -> None:
    print(f"\n{report.state}")
    if report.filled:
        print("  filled in: " + ", ".join(f.question for f in report.filled))
    for field in report.left:
        required = " (required)" if field.required else ""
        print(f"  left for you{required}: {field.question or 'a field without a label'}")
    if report.state is RunState.PAUSED_UNKNOWN_FIELD and not report.left:
        print("  No form found. Open the application form in the browser window.")
    wait_for_enter(page, _ADVICE[report.state])


def browser_problem(error: Error) -> str:
    if "closed" in error.message:
        return str(WindowClosedError())
    return f"The browser reported a problem: {error.message.splitlines()[0]}"
