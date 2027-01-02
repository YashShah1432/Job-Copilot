"""`--replies`: look in the user's Gmail for answers of companies, and draft a friendly reminder."""

import contextlib
import sqlite3
import time
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from job_copilot.automation.ending import MAX_WORDS, Ending, How
from job_copilot.automation.form_filler import upload_file
from job_copilot.console import say, tell_phone
from job_copilot.core.application_email import (
    EmailError,
    GmailAccount,
    build_email,
    find_application_email,
    load_gmail_account,
    save_email_file,
    save_gmail_draft,
)
from job_copilot.core.database import DATABASE_NAME, open_database
from job_copilot.core.jobs import JobStatus
from job_copilot.core.mailbox import find_mail, open_inbox
from job_copilot.core.paths import get_user_data_dir
from job_copilot.core.phone_messages import Kind
from job_copilot.core.replies import (
    GOOD_NEWS,
    Application,
    NewReply,
    ReplyKind,
    ReplyStore,
    confirms,
    search_words,
)
from job_copilot.core.resume import Contact, load_resume
from job_copilot.core.settings import Config, load_settings
from job_copilot.core.text import plural

LOOK_SECONDS = 15
MANY_LOOKS = 12
CONFIRM_DAYS = 3

LABELS = {
    ReplyKind.RECEIVED: "application received",
    ReplyKind.OTHER: "wrote to you",
    ReplyKind.TEST: "test to do",
    ReplyKind.INTERVIEW: "interview",
    ReplyKind.OFFER: "offer",
    ReplyKind.REJECTED: "rejected",
    ReplyKind.NONE: "no answer",
}


@dataclass(frozen=True)
class FollowUp:
    in_gmail: bool
    path: str
    # Empty if no address is known, so the user must add one.
    to: str


class ConfirmationMail:
    """Looks for the email with which a company confirms an application, once one may be sent."""

    def __init__(self, account: GmailAccount, company: str, title: str) -> None:
        self._account = account
        self._company = company
        self._title = title
        self._since = datetime.now(UTC)
        self._next_look = 0.0
        self._looks = 0

    @classmethod
    def of(cls, data_dir: Path, email: str, company: str, title: str) -> "ConfirmationMail | None":
        """None if the user's Gmail is not connected, or the company is not known."""
        with contextlib.suppress(EmailError, OSError, ValueError):
            if company and (account := load_gmail_account(data_dir, email)):
                return cls(account, company, title)
        return None

    def __call__(self) -> Ending | None:
        """Never raises, and only connects now and then."""
        if time.monotonic() < self._next_look:
            return None
        self._looks += 1
        try:
            with open_inbox(self._account) as inbox:
                mails = inbox.since(self._since)
        except EmailError:
            mails = []
        # Soon after an application the email is likely, and later the user is only writing.
        pause = LOOK_SECONDS if self._looks < MANY_LOOKS else LOOK_SECONDS * 8
        self._next_look = time.monotonic() + pause
        for mail in mails:
            if confirms(mail, self._company, self._title):
                return Ending(How.SENT, f"{mail.sender} wrote: {mail.subject}"[:MAX_WORDS])
        return None


def check_replies() -> int:
    data_dir = get_user_data_dir()
    if not (data_dir / DATABASE_NAME).exists():
        say("No database yet. Run: job-copilot --init")
        return 1
    try:
        account = load_gmail_account(data_dir, load_resume(data_dir).contact.email)
        if account is None:
            say("To look for answers, connect your Gmail first. Run: job-copilot --gmail")
            return 1
        after_days = load_settings(data_dir / "config.json", Config).follow_up_days
        with closing(open_database(data_dir / DATABASE_NAME)) as conn:
            look_for_replies(conn, account)
            waiting = len(ReplyStore(conn).to_follow_up(after_days, datetime.now(UTC)))
    except (EmailError, OSError, ValueError) as error:
        say(error)
        return 1
    if waiting:
        say(f"\n{plural(waiting, 'application')} got no answer for {plural(after_days, 'day')}.")
        say("The dashboard can write a reminder for each. You send it.")
    return 0


def find_confirmations(conn: sqlite3.Connection, data_dir: Path) -> None:
    """Mark what was sent lately without JobCopilot seeing it. Needs the user's Gmail."""
    try:
        open_ones = [a for a in ReplyStore(conn).applications(datetime.now(UTC)) if _is_open(a)]
        account = load_gmail_account(data_dir, load_resume(data_dir).contact.email)
        if open_ones and account:
            look_for_replies(conn, account, open_ones)
    except (EmailError, OSError, ValueError) as error:
        say(error)  # it only saves the user a click


def _is_open(application: Application) -> bool:
    is_recent = application.applied_at > datetime.now(UTC) - timedelta(days=CONFIRM_DAYS)
    return is_recent and application.status == JobStatus.AWAITING_REVIEW


def look_for_replies(
    conn: sqlite3.Connection, account: GmailAccount, only: list[Application] | None = None
) -> list[NewReply]:
    """Read the emails that name a company the user applied to. Returns the new answers."""
    store = ReplyStore(conn)
    applications = only or store.applications(datetime.now(UTC))
    if not applications:
        say("No application to look for yet.")
        return []
    phrases = list(dict.fromkeys(search_words(a.company) for a in applications))
    say(f"Looking in your Gmail for answers from {_companies(len(phrases))}")
    since = min(a.applied_at for a in applications).date()
    mails = {
        mail.message_id: mail for _, found in find_mail(account, phrases, since) for mail in found
    }
    in_order = sorted(mails.values(), key=lambda mail: mail.received_at)
    new = [reply for mail in in_order if (reply := store.add(mail, applications))]
    for reply in new:
        say(f"  {reply.application.company}: {LABELS[reply.kind]} ({reply.subject})")
        if reply.kind is not ReplyKind.RECEIVED:  # an automatic one, which changes nothing
            kind = Kind.INTERVIEW if reply.kind in GOOD_NEWS else Kind.REPLY
            title = f"{reply.application.company}: {LABELS[reply.kind]}"
            tell_phone(kind, title, f"{reply.application.title}. {reply.subject}", "jobs/applied")
    if not new:
        say("  Nothing new.")
    return new


def _companies(count: int) -> str:
    return "1 company" if count == 1 else f"{count} companies"


def write_follow_up(conn: sqlite3.Connection, data_dir: Path, job_id: int) -> FollowUp:
    """Put a short reminder in the user's drafts, or in a file. Never sends."""
    store = ReplyStore(conn)
    application = next(
        (a for a in store.applications(datetime.now(UTC)) if a.job_id == job_id), None
    )
    if application is None:
        raise ValueError("Only for a job you applied to in the last three months.")
    contact = load_resume(data_dir).contact
    job = conn.execute("SELECT jd_text FROM jobs WHERE id = ?", (job_id,)).fetchone()
    to = find_application_email(job["jd_text"] or "") or ""
    pdf = _sent_resume(conn, job_id)
    attachment = upload_file(pdf, contact.name) if pdf else None
    email = build_email(
        sender=contact.email,
        name=contact.name,
        to=to,
        subject=f"My application for {application.title}",
        body=_text(application.title, application.company, application.applied_at, contact, pdf),
        resume=attachment["buffer"] if attachment else b"",
        file_name=attachment["name"] if attachment else "",
    )
    if account := load_gmail_account(data_dir, contact.email):
        save_gmail_draft(account, email)
        result = FollowUp(in_gmail=True, path="", to=to)
    else:
        path = save_email_file(data_dir / "emails", email)
        result = FollowUp(in_gmail=False, path=str(path), to=to)
    store.close_follow_up(job_id, drafted=True)
    return result


def _sent_resume(conn: sqlite3.Connection, job_id: int) -> Path | None:
    row = conn.execute(
        "SELECT pdf_path FROM tailored_resumes WHERE job_id = ? ORDER BY id DESC LIMIT 1", (job_id,)
    ).fetchone()
    path = Path(row["pdf_path"]) if row else None
    return path if path and path.is_file() else None


def _text(title: str, company: str, applied_at: datetime, contact: Contact, pdf: object) -> str:
    day = applied_at.astimezone()
    attached = "My resume is attached again. " if pdf else ""
    signature = "\n".join(["Regards,", contact.name, contact.phone, contact.email])
    return (
        "Hello,\n\n"
        f"I applied for the {title} position at {company} on {day.day} {day:%B} and wanted to ask"
        " if there is any news. I am still interested in the role.\n\n"
        f"{attached}Please let me know if you need anything else from me.\n\n"
        f"{signature}\n"
    )
