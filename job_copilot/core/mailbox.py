"""Look for emails in the user's Gmail. Read-only: nothing is marked as read, moved or sent."""

import email
import email.policy
import imaplib
import re
import time
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime
from email.message import EmailMessage
from email.utils import parseaddr

from job_copilot.core.application_email import (
    GMAIL_SERVER,
    TIMEOUT_SECONDS,
    EmailError,
    GmailAccount,
)
from job_copilot.core.text import html_to_text

MAX_PER_SEARCH = 25
MAX_BYTES = 150_000  # the text comes before attachments
MAX_TEXT = 8_000


@dataclass(frozen=True)
class Mail:
    message_id: str
    sender_name: str
    sender_address: str
    subject: str
    text: str
    received_at: datetime
    # A newsletter or another mail that went to many people.
    is_bulk: bool = False

    @property
    def sender(self) -> str:
        return self.sender_name or self.sender_address


def find_mail(
    account: GmailAccount, phrases: Iterable[str], since: date
) -> Iterator[tuple[str, list[Mail]]]:
    """For each phrase, the newest emails that contain it, without spam and the user's own."""
    try:
        with imaplib.IMAP4_SSL(GMAIL_SERVER, timeout=TIMEOUT_SECONDS) as server:
            server.login(account.address, account.app_password)
            _open_all_mail(server)
            seen: dict[bytes, Mail | None] = {}
            for phrase in phrases:
                words = re.sub(r'["\\]', " ", phrase)
                query = f'"{words}" after:{since:%Y/%m/%d} -in:sent -in:drafts -in:chats'
                numbers = _search(server, query)[-MAX_PER_SEARCH:]
                for number in numbers:
                    if number not in seen:
                        seen[number] = _fetch(server, number)
                yield phrase, [mail for number in numbers if (mail := seen[number])]
    except (imaplib.IMAP4.error, OSError) as error:
        # The server's own text could contain account details.
        raise EmailError(
            "Your Gmail could not be read. Check your connection, or run: job-copilot --gmail"
        ) from error


def _open_all_mail(server: imaplib.IMAP4) -> None:
    """Archived mail counts too. Some accounts hide that folder, so the inbox has to do."""
    _, folders = server.list()
    for folder in folders:
        line = folder.decode(errors="replace") if isinstance(folder, bytes) else ""
        name = re.search(r'"[^"]*"\s*$', line)
        if r"\All" in line and name and server.select(name[0].strip(), readonly=True)[0] == "OK":
            return
    server.select("INBOX", readonly=True)


def _search(server: imaplib.IMAP4, query: str) -> list[bytes]:
    # Sent apart from the command, which needs no escaping and allows every language.
    server.literal = query.encode()  # type: ignore[assignment]
    _, found = server.uid("SEARCH", "CHARSET", "UTF-8", "X-GM-RAW")
    return found[0].split() if found and isinstance(found[0], bytes) else []


def _fetch(server: imaplib.IMAP4, number: bytes) -> Mail | None:
    # PEEK leaves the email unread.
    _, parts = server.uid("FETCH", number.decode(), f"(INTERNALDATE BODY.PEEK[]<0.{MAX_BYTES}>)")
    for part in parts:
        if isinstance(part, tuple):
            arrived = imaplib.Internaldate2tuple(part[0])
            return read_mail(
                part[1], datetime.fromtimestamp(time.mktime(arrived), UTC) if arrived else None
            )
    return None


def read_mail(raw: bytes, arrived: datetime | None = None) -> Mail | None:
    """The parts of an email that matter here, or None if it cannot be used."""
    message = email.message_from_bytes(raw, policy=email.policy.default)
    try:
        name, address = parseaddr(str(message["From"] or ""))
        sent = message["Date"].datetime if message["Date"] else None
        received = arrived or sent
        if not address or received is None:
            return None
        bulk = message["List-Unsubscribe"] or str(message["Precedence"] or "") in ("bulk", "list")
        return Mail(
            message_id=str(message["Message-ID"] or f"{address} {received.isoformat()}").strip(),
            sender_name=" ".join(name.split()),
            sender_address=address,
            subject=" ".join(str(message["Subject"] or "").split()),
            text=_text(message)[:MAX_TEXT],
            received_at=received if received.tzinfo else received.replace(tzinfo=UTC),
            is_bulk=bool(bulk),
        )
    except (AttributeError, IndexError, LookupError, TypeError, ValueError):
        return None  # headers that break the rules in ways the library does not expect


def _text(message: EmailMessage) -> str:
    body = message.get_body(("plain", "html"))
    if body is None:
        return ""
    content = str(body.get_content())
    return html_to_text(content) if body.get_content_subtype() == "html" else content
