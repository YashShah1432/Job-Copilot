"""`--replies`: look in the user's Gmail for answers of companies, and draft a friendly reminder."""

import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from job_copilot.automation.form_filler import upload_file
from job_copilot.console import say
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
from job_copilot.core.mailbox import find_mail
from job_copilot.core.paths import get_user_data_dir
from job_copilot.core.replies import NewReply, ReplyKind, ReplyStore, search_words
from job_copilot.core.resume import Contact, load_resume
from job_copilot.core.settings import Config, load_settings
from job_copilot.core.text import plural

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


def look_for_replies(conn: sqlite3.Connection, account: GmailAccount) -> list[NewReply]:
    """Read the emails that name a company the user applied to. Returns the new answers."""
    store = ReplyStore(conn)
    applications = store.applications(datetime.now(UTC))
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
