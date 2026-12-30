"""Look for emails in the user's Gmail. Read-only: nothing is marked as read, moved or sent."""

import contextlib
import email
import email.policy
import html
import imaplib
import re
import time
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, replace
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
MAX_LINKS = 50
MAX_NEWEST = 10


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
    links: tuple[str, ...] = ()
    hosts: frozenset[str] = frozenset()  # of all its links and pictures
    is_spam: bool = False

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
        raise _unreadable() from error


class Inbox:
    """Emails that arrive while somebody waits for them, over one connection."""

    def __init__(self, server: imaplib.IMAP4) -> None:
        self._server = server
        self._seen: dict[tuple[bool, bytes], Mail | None] = {}

    def since(self, moment: datetime) -> list[Mail]:
        """The newest emails that came after this moment, whatever they are about.

        Those in the spam folder too, where the codes of unknown companies can end up.
        """
        query = f"after:{int(moment.timestamp())} -in:sent -in:drafts -in:chats"
        found = []
        try:
            _open_all_mail(self._server)  # opening it again shows what is new
            found += self._newest(query, is_spam=False)
            if _open_folder(self._server, r"\Junk"):
                found += self._newest(query, is_spam=True)
        except (imaplib.IMAP4.error, OSError) as error:
            raise _unreadable() from error
        return [mail for mail in found if mail.received_at >= moment.replace(microsecond=0)]

    def _newest(self, query: str, *, is_spam: bool) -> list[Mail]:
        numbers = _search(self._server, query)[-MAX_NEWEST:]
        for number in numbers:
            if (is_spam, number) not in self._seen:
                mail = _fetch(self._server, number)
                self._seen[is_spam, number] = replace(mail, is_spam=is_spam) if mail else None
        return [mail for number in numbers if (mail := self._seen[is_spam, number])]


@contextlib.contextmanager
def open_inbox(account: GmailAccount) -> Iterator[Inbox]:
    try:
        server = imaplib.IMAP4_SSL(GMAIL_SERVER, timeout=TIMEOUT_SECONDS)
    except OSError as error:
        raise _unreadable() from error
    with server:
        try:
            server.login(account.address, account.app_password)
        except (imaplib.IMAP4.error, OSError) as error:
            raise _unreadable() from error
        yield Inbox(server)


def _unreadable() -> EmailError:
    # The server's own text could contain account details.
    return EmailError(
        "Your Gmail could not be read. Check your connection, or run: job-copilot --gmail"
    )


def _open_all_mail(server: imaplib.IMAP4) -> None:
    """Archived mail counts too. Some accounts hide that folder, so the inbox has to do."""
    if not _open_folder(server, r"\All"):
        server.select("INBOX", readonly=True)


def _open_folder(server: imaplib.IMAP4, kind: str) -> bool:
    """Folders have other names in each language, but Gmail marks what they are for."""
    _, folders = server.list()
    for folder in folders:
        line = folder.decode(errors="replace") if isinstance(folder, bytes) else ""
        name = re.search(r'"[^"]*"\s*$', line)
        if kind in line and name and server.select(name[0].strip(), readonly=True)[0] == "OK":
            return True
    return False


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
            links=_links(message),
            hosts=_hosts(message),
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


def _hosts(message: EmailMessage) -> frozenset[str]:
    body = message.get_body(("html", "plain"))
    content = html.unescape(str(body.get_content())) if body else ""
    return frozenset(host.casefold() for host in re.findall(r"https?://([\w.-]+\w)", content))


def _links(message: EmailMessage) -> tuple[str, ...]:
    body = message.get_body(("html", "plain"))
    if body is None:
        return ()
    content = str(body.get_content())
    found = re.findall(r"""href\s*=\s*["']([^"'\s]+)""", content, re.IGNORECASE)
    found = [html.unescape(link) for link in found] or re.findall(r"https://[^\s<>\"')]+", content)
    return tuple(dict.fromkeys(found))[:MAX_LINKS]
