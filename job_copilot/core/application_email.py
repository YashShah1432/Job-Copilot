"""Applications by email: find the address, and hand the finished email to the user's Gmail.

Nothing here can send an email. The user presses Send.
"""

import imaplib
import os
import re
import time
from dataclasses import dataclass
from datetime import datetime
from email.message import EmailMessage
from email.utils import formataddr
from pathlib import Path

from dotenv import dotenv_values

from job_copilot.core.vault import VaultError, read_encrypted, write_encrypted

GMAIL_SERVER = "imap.gmail.com"
TIMEOUT_SECONDS = 30
GMAIL_FILE = "gmail.secret"

_ADDRESS = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)*\.[a-z]{2,}", re.I)
_INVITES = re.compile(
    r"\b(?:apply|applications?|resumes?|cvs?|curriculum|send|share|drop|submit|interested|mail us"
    r"|e-?mail (?:your|to|at)|reach out|careers?|jobs?|hr|recruit\w*|talent|hiring)\b",
    re.I,
)
_OTHER_PURPOSE = re.compile(
    r"accommodat|disabilit|accessib|privacy|gdpr|data protection|fraud|scam|phishing|unsubscribe"
    r"|press|media enquir|customer (?:care|support)|complaint",
    re.I,
)
# Said after an address that is only there for questions.
_TAKES_NONE = re.compile(
    r"\b(?:inbox|mailbox|e-?mail|address(?:es)?)\b[^.]{0,30}\b(?:not|cannot|never)\b[^.]{0,40}"
    r"\b(?:resumes?|cvs?|applications?)\b"
    r"|\bnot (?:accept|process)\w* (?:resumes?|cvs?|applications?) (?:by|via|through|over) e-?mail"
    r"|\bapplications? must be (?:made|submitted) (?:through|via|on|using) (?!(?:this )?e-?mail)",
    re.I,
)


class EmailError(Exception):
    """The draft could not be saved. The message is safe to show."""


@dataclass(frozen=True)
class GmailAccount:
    address: str
    app_password: str


def find_application_email(text: str) -> str | None:
    """The address a posting asks to send applications to, if there is one."""
    for match in _ADDRESS.finditer(text):
        # Judge the address by the sentence around it.
        before = re.split(r"[.!?]\s|\n\s*\n", text[max(0, match.start() - 200) : match.start()])[-1]
        after = re.split(r"[.!?]\s|\n\s*\n", text[match.end() : match.end() + 100])[0]
        around = f"{before} {match[0].split('@')[0]} {after}"
        if _TAKES_NONE.search(text[match.end() : match.end() + 250]):
            continue
        if _INVITES.search(around) and not _OTHER_PURPOSE.search(around):
            return match[0]
    return None


def build_email(
    *, sender: str, name: str, to: str, subject: str, body: str, resume: bytes, file_name: str
) -> EmailMessage:
    email = EmailMessage()
    email["From"] = formataddr((name, sender))
    if to:
        email["To"] = to
    email["Subject"] = " ".join(subject.split())
    email.set_content(body)
    if resume:
        email.add_attachment(resume, maintype="application", subtype="pdf", filename=file_name)
    return email


def save_email_file(folder: Path, email: EmailMessage) -> Path:
    """Keep the email as a file. `X-Unsent` makes mail programs open it as a draft."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"email-{datetime.now():%Y%m%d-%H%M%S-%f}.eml"
    path.write_bytes(b"X-Unsent: 1\n" + email.as_bytes())
    return path


def load_gmail_account(data_dir: Path, address: str) -> GmailAccount | None:
    """The account for saving drafts, or None if the user has not set an app password."""
    values = dotenv_values(data_dir / ".env") | os.environ
    password = clean_app_password(values.get("GMAIL_APP_PASSWORD") or "")
    saved = data_dir / GMAIL_FILE
    if not password and saved.exists():
        try:
            password = read_encrypted(saved, GMAIL_FILE).decode()
        except (OSError, VaultError) as error:
            raise EmailError(
                "The saved Gmail password cannot be read. Run: job-copilot --gmail"
            ) from error
    return GmailAccount(address, password) if password else None


def clean_app_password(typed: str) -> str:
    """Google shows it in groups of four, and it may be pasted together with its name."""
    return re.sub(r"\s", "", typed).removeprefix("GMAIL_APP_PASSWORD=").strip("\"'")


def save_app_password(data_dir: Path, password: str) -> None:
    write_encrypted(data_dir / GMAIL_FILE, GMAIL_FILE, password.encode())


def check_gmail(account: GmailAccount) -> None:
    """Log in and out again. Raises EmailError if Gmail refuses."""
    try:
        with imaplib.IMAP4_SSL(GMAIL_SERVER, timeout=TIMEOUT_SECONDS) as server:
            server.login(account.address, account.app_password)
    except (imaplib.IMAP4.error, OSError) as error:
        # The server's own text could contain account details.
        raise EmailError(
            f"Gmail refused the login for {account.address}. Check the app password and that it "
            "was made for this account."
        ) from error


def save_gmail_draft(account: GmailAccount, email: EmailMessage) -> None:
    """Put the email in Gmail's Drafts folder, over an encrypted connection."""
    try:
        with imaplib.IMAP4_SSL(GMAIL_SERVER, timeout=TIMEOUT_SECONDS) as server:
            server.login(account.address, account.app_password)
            status, _ = server.append(
                _drafts_folder(server),
                r"(\Draft)",
                imaplib.Time2Internaldate(time.time()),
                email.as_bytes(),
            )
    except (imaplib.IMAP4.error, OSError) as error:
        # The server's own text could contain account details.
        raise EmailError(
            "Gmail did not accept the draft. Check your connection, or run: job-copilot --gmail"
        ) from error
    if status != "OK":
        raise EmailError("Gmail did not save the draft.")


def _drafts_folder(server: imaplib.IMAP4) -> str:
    """Its name depends on the language of the account, but its flag does not."""
    _, folders = server.list()
    for folder in folders:
        line = folder.decode(errors="replace") if isinstance(folder, bytes) else ""
        if r"\Drafts" in line and (name := re.search(r'"[^"]*"\s*$', line)):
            return name[0].strip()
    return '"[Gmail]/Drafts"'
