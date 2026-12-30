"""Use the login the user saved for job sites, so that they need not log in by hand."""

import logging
import sqlite3
from contextlib import closing
from logging.handlers import RotatingFileHandler
from pathlib import Path

from playwright.sync_api import BrowserContext

from job_copilot.automation.browser import current_page
from job_copilot.automation.job_page import needs_login
from job_copilot.automation.sign_in import SignIn
from job_copilot.console import YES_NO, ask_user, console, say
from job_copilot.core.answers import AnswerBook
from job_copilot.core.application_email import EmailError, load_gmail_account
from job_copilot.core.database import DATABASE_NAME, open_database
from job_copilot.core.job_url import employer_host
from job_copilot.core.mailbox import open_inbox
from job_copilot.core.paths import get_user_data_dir
from job_copilot.core.resume import load_resume
from job_copilot.core.site_login import LOGIN_FILE, SiteAccounts, load_site_login
from job_copilot.core.vault import VaultError

STEPS_LOG = "login_steps.log"


def is_login_saved() -> bool:
    return (get_user_data_dir() / LOGIN_FILE).exists()


def saved_sign_in(
    context: BrowserContext,
    conn: sqlite3.Connection,
    data_dir: Path,
    book: AnswerBook | None = None,
    company: str = "",
) -> SignIn | None:
    """What logs in with the saved login, or None if the user has not saved one."""
    try:
        login = load_site_login(data_dir)
    except VaultError as error:
        say(error)
        return None
    if login is None:
        return None

    def may_use_at(host: str) -> bool:
        question = (
            f"\nThis site asks for a login, and JobCopilot does not know it:\n{host}\n"
            "Use your saved login there? Say yes only if this is the company's own page.\n"
            "JobCopilot asks once per site."
        )
        return ask_user(current_page(context), question, YES_NO).casefold() in ("yes", "y")

    def may_use_mail(description: str) -> bool:
        question = (
            f"\nAn email with a code came, but its sender may not be this site:\n{description}\n"
            f"Enter its code at {employer_host(current_page(context).url)}?\n"
            "Say yes only if it is from the company you are applying to."
        )
        return ask_user(current_page(context), question, YES_NO).casefold() in ("yes", "y")

    try:
        address = load_resume(data_dir).contact.email
        account = load_gmail_account(data_dir, address)
    except (EmailError, OSError, ValueError):  # a login without a code still works
        account = None
    can_read = account is not None and account.address.casefold() == login.email.casefold()
    return SignIn(
        login,
        SiteAccounts(conn),
        book,
        may_use_at,
        (lambda: open_inbox(account)) if account and can_read else None,
        say,
        console().check,
        company,
        may_use_mail,
        steps_log(data_dir).info,
    )


def steps_log(data_dir: Path) -> logging.Logger:
    """What the login pages and emails looked like, without codes, passwords or typed text."""
    log, path = logging.getLogger("job_copilot.login_steps"), str(data_dir / STEPS_LOG)
    if [getattr(handler, "baseFilename", "") for handler in log.handlers] != [path]:
        for handler in list(log.handlers):
            log.removeHandler(handler)
            handler.close()
        file = RotatingFileHandler(
            path, maxBytes=300_000, backupCount=1, encoding="utf-8", delay=True
        )
        file.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
        log.addHandler(file)
        log.setLevel(logging.INFO)
        log.propagate = False
    return log


def log_in_by_itself(context: BrowserContext, address: str) -> bool:
    """Log in to a portal whose login page is open. Never creates an account there."""
    data_dir = get_user_data_dir()
    if not is_login_saved() or not (data_dir / DATABASE_NAME).exists():
        return False
    with closing(open_database(data_dir / DATABASE_NAME)) as conn:
        sign_in = saved_sign_in(context, conn, data_dir)
        return bool(sign_in and sign_in(context, lambda page: needs_login(page, address)))
