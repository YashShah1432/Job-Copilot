"""Answers from companies: what an email says, which application it belongs to, and what was found.

Fixed rules decide, so the text of an email never leaves this computer. It is not saved either.
"""

import re
import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any

from job_copilot.core.database import transaction, utc_text
from job_copilot.core.jobs import JobStatus, JobStore, normalise_company
from job_copilot.core.mail_code import is_for_login
from job_copilot.core.mailbox import Mail
from job_copilot.core.text import contains_phrase, normalise

# Older applications are no longer looked for in the mail, and need no reminder.
MAX_AGE_DAYS = 90
MAX_REMINDER_AGE_DAYS = 45


class ReplyKind(StrEnum):
    RECEIVED = "RECEIVED"  # the application arrived
    OTHER = "OTHER"  # they wrote something else
    TEST = "TEST"
    INTERVIEW = "INTERVIEW"
    OFFER = "OFFER"
    REJECTED = "REJECTED"
    NONE = "NONE"  # the user says that there was no real answer


# These settle how an application stands. The others only say that somebody wrote.
DECISIVE = (
    ReplyKind.TEST,
    ReplyKind.INTERVIEW,
    ReplyKind.OFFER,
    ReplyKind.REJECTED,
    ReplyKind.NONE,
)
GOOD_NEWS = (ReplyKind.TEST, ReplyKind.INTERVIEW, ReplyKind.OFFER)


@dataclass(frozen=True)
class Application:
    job_id: int
    company: str
    title: str
    status: str
    applied_at: datetime


@dataclass(frozen=True)
class NewReply:
    application: Application
    kind: ReplyKind
    subject: str


def _pattern(*parts: str) -> re.Pattern[str]:
    return re.compile("|".join(parts), re.I)


_OTHERS = r"(?:other|another|different) (?:candidates?|applicants?|profiles?)"
_REJECTED = _pattern(
    r"\bregret to (?:inform|let you know|tell|say)\b",
    r"\b(?:not|unable to|cannot|won't) (?:be |to )?(?:mov\w+|proceed\w*|go(?:ing)?|progress\w*"
    r"|continu\w+|tak\w+|consider\w*|pursu\w+)\b.{0,60}\b(?:forward|ahead|further|application"
    r"|candidature|candidacy|profile|next (?:stage|step|round))",
    rf"\b(?:mov\w+|proceed\w*|gone|go(?:ing)?|continu\w+|pursu\w+|chos\w+|select\w+)\b"
    rf".{{0,30}}\b{_OTHERS}",
    r"\bnot (?:been |be )?(?:selected|shortlisted|successful|a (?:good |right )?(?:fit|match))\b",
    r"\b(?:application|candidature) (?:was|is|has been) (?:unsuccessful|rejected|declined)\b",
    r"\b(?:position|role|job|vacancy|opening)\b.{0,30}\b(?:has|have) (?:now |already |since )?been"
    r" (?:filled|closed|cancelled|put on hold)\b",
)
_OFFER = _pattern(
    r"\b(?:pleased|happy|delighted|excited|glad|thrilled) to (?:offer|extend)\b"
    r"(?!.{0,40}interview)",
    r"\b(?:your|attached|the) (?:\w+ )?offer letter\b",
)
_INTERVIEW = _pattern(
    r"\b(?:invit\w+|schedul\w+|arrang\w+|book|set up|confirm\w*|join)\b.{0,60}\b(?:interview"
    r"|call|conversation|chat|discussion)\b",
    r"\binterview\b.{0,60}\b(?:schedul\w+|invit\w+|confirmed|slots?|details)\b",
    r"\b(?:like|love|want|keen) to (?:speak|talk|meet|connect|chat|interview)\b",
    r"\byou (?:have been|are|were|'ve been|got) (?:shortlisted|selected for)\b",
    r"\b(?:moving|move|advance|advancing|progressing) you to the next\b",
)
_TEST = _pattern(
    r"\b(?:online|coding|technical|skills?|aptitude|programming|cognitive|hiring)"
    r" (?:tests?|assessments?|challenges?|exams?)\b",
    r"\b(?:take|complete|start|begin|attempt|finish|submit|solve)\b.{0,50}\b(?:assessment|test"
    r"|assignment|challenge|case study)\b",
    r"\bassessment (?:link|invit\w+)\b",
    r"\btake[- ]home\b",
    r"\b(?:hacker ?rank|hacker ?earth|codility|codesignal|testgorilla|mercer \W? ?mettl)\b",
)
_RECEIVED = _pattern(
    r"\b(?:thank you|thanks) for (?:applying|your application|submitting)\b",
    r"\b(?:received|submitted|sent)\b.{0,40}\bapplication\b",
    r"\bapplication\b.{0,60}\b(?:received|sent|submitted)\b",
    r"\bapplied (?:to|for)\b",
)
# Also said to people who only made a profile.
_INTERESTED = _pattern(
    r"\b(?:thank you|thanks) for your (?:recent )?interest"
    r" in (?:the|our|joining|working|this|a|an)\b"
)
# "If you are shortlisted, we will invite you" says nothing yet. Neither does "we will contact
# suitable candidates to schedule an interview".
_IF = re.compile(r"\b(?:if|should|unless|in case|whether)\b", re.I)
_CONDITION = re.compile(rf"{_IF.pattern}|\b(?:once|when|may|might|could)\b", re.I)
_LATER = re.compile(
    r"\b(?:will|shall|we'll|they'll)\b(?!.{0,25}\b(?:not|be held|take place)\b)"
    r"|\b(?:qualified|suitable|successful|selected|shortlisted) (?:candidates|applicants)\b"
    r"|\bour (?:hiring |interview |recruitment )?process\b",
    re.I,
)
_WARNING = re.compile(r"\b(?:never|fraud\w*|scams?|fake|beware|impersonat\w+)\b", re.I)
_ABOUT_APPLYING = re.compile(
    r"\b(?:appl(?:y|ied|ying|ications?)|interest|interview\w*|position|role|candida\w+|team|career\w*"
    r"|opportunity|opening|recruit\w*|hiring)\b",
    re.I,
)
# Words that a company's sender name or address often leaves out.
_LOOSE_WORDS = frozenset(
    [
        "ai",
        "global",
        "group",
        "india",
        "international",
        "labs",
        "services",
        "software",
        "solutions",
        "systems",
        "tech",
        "technologies",
        "technology",
    ]
)


def classify(mail: Mail) -> ReplyKind | None:
    """What the email says about an application, or None if it does not say anything."""
    if is_for_login(mail):
        return None
    sentences = [mail.subject, *_sentences(mail.text)]
    if any(_says(_REJECTED, sentence, _IF) for sentence in sentences):
        return ReplyKind.REJECTED
    for kind, pattern in (
        (ReplyKind.OFFER, _OFFER),
        (ReplyKind.INTERVIEW, _INTERVIEW),
        (ReplyKind.TEST, _TEST),
    ):
        if any(_says(pattern, sentence, _CONDITION, _LATER) for sentence in sentences):
            return kind
    if any(_RECEIVED.search(said) or _INTERESTED.search(said) for said in sentences):
        return ReplyKind.RECEIVED
    return None


def _says(pattern: re.Pattern[str], sentence: str, *doubts: re.Pattern[str]) -> bool:
    found = pattern.search(sentence)
    if found is None or _WARNING.search(sentence):
        return False
    before = sentence[: found.end()]
    return not any(doubt.search(before) for doubt in doubts)


def _sentences(text: str) -> list[str]:
    """The new part of an email. What it quotes from earlier ones is left out."""
    kept: list[str] = []
    for line in text.replace("\u2019", "'").splitlines():
        if re.match(r"\s*(?:On .{5,150} wrote:|-{2,} ?Original Message|From: .+@)", line):
            break
        if not line.lstrip().startswith(">"):
            kept.append(line.strip())
    # Plain emails break their lines anywhere, so only an empty line ends a paragraph.
    paragraphs = re.split(r"\n\s*\n", "\n".join(kept))
    return [
        sentence
        for paragraph in paragraphs
        for sentence in re.split(r"(?<=[.!?])\s+", " ".join(paragraph.split()))
        if sentence
    ]


def names_company(mail: Mail, company: str) -> bool:
    """Whether the email comes from this company, or is about an application there."""
    if is_from(mail, company) or contains_phrase(normalise(mail.subject), _short(company)):
        return True
    return any(
        contains_phrase(normalise(sentence), _short(company)) and _ABOUT_APPLYING.search(sentence)
        for sentence in _sentences(mail.text)
    )


def confirms(mail: Mail, company: str, title: str) -> bool:
    """Whether the email says that an application which was just sent has arrived."""
    if classify(mail) is not ReplyKind.RECEIVED or not names_company(mail, company):
        return False
    text = normalise(f"{mail.subject} {mail.text}")
    names_job = bool(title) and contains_phrase(text, normalise(title))
    is_clear = any(_RECEIVED.search(said) for said in [mail.subject, *_sentences(mail.text)])
    return names_job or (is_clear and is_from(mail, company))


def is_from(mail: Mail, company: str) -> bool:
    name = _short(company)
    if contains_phrase(normalise(mail.sender_name), name):
        return True
    domain = mail.sender_address.rpartition("@")[2].casefold()
    compact = name.replace(" ", "")
    return len(compact) >= 3 and compact in re.split(r"[.-]", domain)


def search_words(company: str) -> str:
    """What to look for in the mailbox."""
    return _short(company)


def _short(company: str) -> str:
    words = normalise_company(company).split()
    while len(words) > 1 and words[-1] in _LOOSE_WORDS:
        words.pop()
    return " ".join(words)


class ReplyStore:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def applications(self, now: datetime) -> list[Application]:
        """What was applied to lately, newest first, also where the user never confirmed it."""
        rows = self._conn.execute(
            """SELECT * FROM (
                 SELECT id, company, title, status, COALESCE(
                   (SELECT max(created_at) FROM job_events
                    WHERE job_id = jobs.id AND status = jobs.status), updated_at) AS applied_at
                 FROM jobs WHERE status IN (?, ?) AND company != ''
               ) WHERE applied_at >= ? ORDER BY applied_at DESC, id DESC""",
            (
                JobStatus.APPLIED,
                JobStatus.AWAITING_REVIEW,
                utc_text(now - timedelta(days=MAX_AGE_DAYS)),
            ),
        )
        return [
            Application(
                *(row["id"], row["company"], row["title"], row["status"]),
                datetime.fromisoformat(row["applied_at"]),
            )
            for row in rows
        ]

    def add(self, mail: Mail, applications: Iterable[Application]) -> NewReply | None:
        """Save what an email says, if it is new and belongs to one of these applications."""
        if is_for_login(mail):
            return None
        if self._conn.execute(
            "SELECT 1 FROM replies WHERE message_id = ?", (mail.message_id,)
        ).fetchone():
            return None
        possible = [
            application
            for application in applications
            # A confirmation can arrive before the user has said that they submitted it.
            if mail.received_at >= application.applied_at - timedelta(days=1)
            and names_company(mail, application.company)
        ]
        kind = classify(mail)
        if kind is None and any(is_from(mail, a.company) for a in possible) and not mail.is_bulk:
            kind = ReplyKind.OTHER
        text = normalise(f"{mail.subject} {mail.text}")
        named = [a for a in possible if contains_phrase(text, normalise(a.title))]
        # Without the title, only a job that was surely applied to can be meant, or the only one
        # that was begun there.
        sure = named or [a for a in possible if a.status == JobStatus.APPLIED]
        if not sure and len(possible) == 1 and confirms(mail, possible[0].company, ""):
            sure = possible
        if kind is None or not sure:
            return None
        application = sure[0]
        if application.status != JobStatus.APPLIED:
            if kind is ReplyKind.OTHER:
                return None
            JobStore(self._conn).set_status(
                application.job_id, JobStatus.APPLIED, detail="they answered by email"
            )
        self._insert(
            application.job_id, mail.message_id, kind, mail.sender, mail.subject, mail.received_at
        )
        return NewReply(application, kind, mail.subject)

    def set_by_user(self, job_id: int, kind: ReplyKind) -> None:
        now = datetime.now(UTC)
        self._insert(job_id, f"user:{job_id}:{now.isoformat()}", kind, "", "You entered this", now)

    def detach(self, reply_id: int) -> None:
        """The email is not about this job. It is remembered, so that it does not come back."""
        with transaction(self._conn):
            changed = self._conn.execute(
                "UPDATE replies SET job_id = NULL WHERE id = ?", (reply_id,)
            )
            if not changed.rowcount:
                raise KeyError(reply_id)

    def of_job(self, job_id: int) -> list[dict[str, Any]]:
        """Newest first."""
        rows = self._conn.execute(
            "SELECT id, kind, sender, subject, received_at FROM replies WHERE job_id = ?"
            " ORDER BY received_at DESC, id DESC",
            (job_id,),
        )
        return [dict(row) for row in rows]

    def latest(self, limit: int = 10) -> list[dict[str, Any]]:
        rows = self._conn.execute(
            """SELECT r.kind, r.subject, r.received_at, r.job_id, j.company, j.title
               FROM replies r JOIN jobs j ON j.id = r.job_id
               WHERE r.kind != ? ORDER BY r.received_at DESC, r.id DESC LIMIT ?""",
            (ReplyKind.NONE, limit),
        )
        return [dict(row) for row in rows]

    def standing(self, job_id: int) -> ReplyKind | None:
        return standing(ReplyKind(reply["kind"]) for reply in self.of_job(job_id))

    def to_follow_up(self, after_days: int, now: datetime) -> list[Application]:
        """Applications without a real answer for this long, oldest first."""
        done = {row["job_id"] for row in self._conn.execute("SELECT job_id FROM follow_ups")}
        newest = now - timedelta(days=after_days)
        oldest = now - timedelta(days=max(MAX_REMINDER_AGE_DAYS, after_days + 7))
        due = [
            application
            for application in self.applications(now)
            if application.status == JobStatus.APPLIED
            and oldest <= application.applied_at <= newest
            and application.job_id not in done
            and self.standing(application.job_id) in (None, ReplyKind.RECEIVED)
        ]
        return due[::-1]

    def close_follow_up(self, job_id: int, *, drafted: bool) -> None:
        JobStore(self._conn).get(job_id)  # raises KeyError if there is no such job
        self._conn.execute(
            "INSERT OR REPLACE INTO follow_ups (job_id, drafted, decided_at) VALUES (?, ?, ?)",
            (job_id, drafted, utc_text()),
        )

    def _insert(
        self, job_id: int, message_id: str, kind: ReplyKind, sender: str, subject: str, at: datetime
    ) -> None:
        JobStore(self._conn).get(job_id)
        self._conn.execute(
            "INSERT INTO replies (job_id, message_id, kind, sender, subject, received_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (job_id, message_id, kind, sender, subject, utc_text(at)),
        )


def standing(newest_first: Iterable[ReplyKind]) -> ReplyKind | None:
    """How an application stands after these answers."""
    kinds = list(newest_first)
    decided = next((kind for kind in kinds if kind in DECISIVE), None)
    if decided is ReplyKind.NONE:
        return None
    return decided or next(iter(kinds), None)
