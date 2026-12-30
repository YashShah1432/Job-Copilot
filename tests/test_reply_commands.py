"""Looking for answers in Gmail and writing reminders, against a mail server on this computer."""

import email
import email.policy
import imaplib
import sqlite3
from collections.abc import Iterator
from contextlib import closing
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

from job_copilot import daily_commands
from job_copilot.core.application_email import EmailError, GmailAccount
from job_copilot.core.database import DATABASE_NAME, open_database
from job_copilot.core.jobs import JobPosting, JobStatus, JobStore
from job_copilot.core.mailbox import find_mail, open_inbox
from job_copilot.core.replies import ReplyKind, ReplyStore
from job_copilot.daily_commands import last_result
from job_copilot.main import launch_app
from job_copilot.reply_commands import LABELS, write_follow_up
from tests.mail_server import MailServer
from tests.test_daily import messages as messages  # noqa: PLC0414 - a fixture
from tests.world import World

ACCOUNT = GmailAccount("asha@example.com", "secret")


def raw_mail(company: str, text: str, number: int = 1, subject: str = "Your application") -> bytes:
    return (
        f"From: {company} Careers <jobs@mail.example.com>\r\nSubject: {subject}\r\n"
        f"Message-ID: <{number}@example.com>\r\nDate: Mon, 28 Dec 2026 10:00:00 +0530\r\n"
        'Content-Type: text/plain; charset="utf-8"\r\nContent-Transfer-Encoding: 8bit\r\n\r\n'
        f"{text}"
    ).encode()


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> Iterator[MailServer]:
    with MailServer() as server:
        monkeypatch.setattr(imaplib, "IMAP4_SSL", server.client())
        yield server
        server.shutdown()


@pytest.fixture
def conn(world: World, monkeypatch: pytest.MonkeyPatch) -> Iterator[sqlite3.Connection]:
    """One application at Acme, sent eight days ago, with Gmail connected."""
    monkeypatch.setenv("GMAIL_APP_PASSWORD", "secret")
    with closing(open_database(world.data_dir / DATABASE_NAME)) as conn:
        add_application(conn, "Acme Labs Pvt. Ltd.", 1)
        yield conn


def add_application(conn: sqlite3.Connection, company: str, number: int) -> int:
    store = JobStore(conn)
    link = f"https://jobs.example.com/{number}"
    job_id = store.record(
        JobPosting(portal="linkedin", url=link, title="AI Engineer", company=company)
    ).job_id
    store.set_status(job_id, JobStatus.APPLIED)
    at = (datetime.now(UTC) - timedelta(days=8)).isoformat(timespec="seconds")
    conn.execute("UPDATE job_events SET created_at = ? WHERE job_id = ?", (at, job_id))
    return job_id


def test_mail_is_found_without_changing_anything(server: MailServer) -> None:
    server.mails = [
        raw_mail("Acme", "We regret to inform you."),
        raw_mail("Globex", "Hello", 2),
        raw_mail("Müller & Söhne", "Hallo", 3),
    ]
    phrases = ["acme", "globex", "müller", 'say "hi"\\']
    found = dict(find_mail(ACCOUNT, phrases, date(2026, 12, 20)))
    assert [len(mails) for mails in found.values()] == [1, 1, 1, 0]
    assert found["acme"][0].text == "We regret to inform you."
    assert found["acme"][0].received_at == datetime(2026, 12, 28, 4, 30, tzinfo=UTC)
    assert server.searches[0] == '"acme" after:2026/12/20 -in:sent -in:drafts -in:chats'
    assert server.searches[2].startswith('"müller"')
    assert server.searches[3].count('"') == 2
    # EXAMINE opens the folder read-only.
    assert set(server.commands) <= {
        *("CAPABILITY", "LOGIN", "LIST", "EXAMINE", "UID SEARCH", "UID FETCH", "LOGOUT")
    }


def test_new_mail_is_waited_for_without_changing_anything(server: MailServer) -> None:
    asked = datetime(2026, 12, 28, 4, 29, tzinfo=UTC)
    with open_inbox(ACCOUNT) as inbox:
        assert inbox.since(asked) == []
        server.mails.append(raw_mail("Acme", "Your code is 482913."))
        [mail] = inbox.since(asked)
        assert mail.text == "Your code is 482913."
        assert inbox.since(asked + timedelta(minutes=5)) == []  # Gmail may be less exact
        server.spam.append(raw_mail("Bolt", "Your code is 771204."))
        assert [(m.text[13:19], m.is_spam) for m in inbox.since(asked)] == [
            ("482913", False),
            ("771204", True),
        ]
    assert server.searches[0] == f"after:{int(asked.timestamp())} -in:sent -in:drafts -in:chats"
    assert server.commands.count("LOGIN secret") <= 1
    assert "EXAMINE" in server.commands
    assert not {"SELECT", "UID STORE", "APPEND"} & set(server.commands)
    server.password = "other"  # noqa: S105 - made up
    with pytest.raises(EmailError) as caught, open_inbox(ACCOUNT):
        pass
    assert "secret" not in str(caught.value)


def test_a_refused_login_does_not_show_the_password(server: MailServer) -> None:
    server.password = "other"  # noqa: S105 - made up
    with pytest.raises(EmailError) as caught:
        list(find_mail(ACCOUNT, ["acme"], date(2026, 12, 20)))
    assert "secret" not in str(caught.value)


def test_answers_are_saved_once(
    server: MailServer, conn: sqlite3.Connection, capsys: pytest.CaptureFixture[str]
) -> None:
    server.mails = [
        raw_mail("Acme", "Thank you for applying."),
        raw_mail("Acme", "Your interview is scheduled for Monday.", 2, subject="Next step"),
        raw_mail("Globex", "Acme makes good tools.", 3),
    ]
    assert launch_app(["--replies"]) == 0
    output = capsys.readouterr().out
    assert "answers from 1 company" in output
    assert "Acme Labs Pvt. Ltd.: interview (Next step)" in output
    assert "no answer for 7 days" not in output
    assert ReplyStore(conn).standing(1) == "INTERVIEW"
    assert launch_app(["--replies"]) == 0
    assert "Nothing new" in capsys.readouterr().out


def test_without_gmail_the_user_is_told(
    world: World, capsys: pytest.CaptureFixture[str], server: MailServer
) -> None:
    assert launch_app(["--replies"]) == 1
    assert "connect your Gmail first" in capsys.readouterr().out
    assert server.commands == []


def test_silence_leads_to_a_reminder(
    server: MailServer, conn: sqlite3.Connection, capsys: pytest.CaptureFixture[str]
) -> None:
    assert launch_app(["--replies"]) == 0
    assert "1 application got no answer for 7 days." in capsys.readouterr().out


def test_a_reminder_goes_to_the_drafts(
    world: World, server: MailServer, conn: sqlite3.Connection, tmp_path: Path
) -> None:
    pdf = tmp_path / "Resume_Acme.pdf"
    pdf.write_bytes(b"%PDF-1.4 sent")
    JobStore(conn).add_resume(1, "main.json", "{}", str(pdf), "test-model")
    conn.execute("UPDATE jobs SET jd_text = 'Send your resume to jobs@acme.example.com'")
    written = write_follow_up(conn, world.data_dir, 1)
    assert (written.in_gmail, written.to) == (True, "jobs@acme.example.com")
    [draft] = server.drafts
    message = email.message_from_bytes(draft, policy=email.policy.default)
    assert message["Subject"] == "My application for AI Engineer"
    body = message.get_body(("plain",))
    assert body is not None
    assert "AI Engineer position at Acme Labs Pvt. Ltd. on " in body.get_content()
    assert "My resume is attached again." in body.get_content()
    [attachment] = message.iter_attachments()
    assert attachment.get_content() == b"%PDF-1.4 sent"
    assert "Acme" not in str(attachment.get_filename())
    assert ReplyStore(conn).to_follow_up(7, datetime.now(UTC)) == []


def test_without_gmail_a_reminder_becomes_a_file(
    world: World, conn: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("GMAIL_APP_PASSWORD")
    written = write_follow_up(conn, world.data_dir, 1)
    assert (written.in_gmail, written.to) == (False, "")
    text = Path(written.path).read_bytes()
    assert text.startswith(b"X-Unsent: 1\n")
    assert b"\nTo:" not in text
    assert b"attached" not in text  # there was no resume


def test_only_for_jobs_the_user_applied_to(world: World, conn: sqlite3.Connection) -> None:
    with pytest.raises(ValueError, match="applied to"):
        write_follow_up(conn, world.data_dir, 7)


def test_the_daily_search_announces_an_interview(
    server: MailServer,
    conn: sqlite3.Connection,
    world: World,
    messages: list[tuple[str, str]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(daily_commands, "find_jobs", lambda _: 0)
    server.mails = [raw_mail("Acme", "You have been shortlisted for the next round.")]
    assert launch_app(["--daily"]) == 0
    assert messages == [("Acme Labs Pvt. Ltd.: interview", "Open JobCopilot to go on.")]
    result = last_result(world.data_dir)
    assert result is not None
    assert result.answers == ["Acme Labs Pvt. Ltd.: interview"]

    server.password = "changed"  # noqa: S105 - made up
    assert launch_app(["--daily"]) == 1
    assert "needs you" in messages[-1][1]


def test_every_kind_has_a_name() -> None:
    assert set(LABELS) == set(ReplyKind)
