"""Job records: deduplication, status and history."""

import json
import re
import sqlite3
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from enum import StrEnum

from pydantic import AwareDatetime, BaseModel, ConfigDict

from job_copilot.core.database import transaction, utc_text
from job_copilot.core.job_url import (
    ATS_DOMAINS,
    PORTAL_DOMAINS,
    canonical_url,
    employer_host,
    external_id_from_url,
    identify_site,
)
from job_copilot.core.text import normalise

_COMPANY_SUFFIXES = {
    "co",
    "corp",
    "corporation",
    "gmbh",
    "inc",
    "incorporated",
    "limited",
    "llc",
    "llp",
    "ltd",
    "private",
    "pvt",
}
CITY_ALIASES = {
    "bangalore": "bengaluru",
    "bombay": "mumbai",
    "gurgaon": "gurugram",
    "madras": "chennai",
}


class JobStatus(StrEnum):
    DISCOVERED = "DISCOVERED"
    READY = "READY"
    AWAITING_REVIEW = "AWAITING_REVIEW"
    FAILED = "FAILED"
    SKIPPED_FILTER = "SKIPPED_FILTER"
    SKIPPED_BY_USER = "SKIPPED_BY_USER"
    APPLIED = "APPLIED"


class JobPosting(BaseModel):
    """A job as seen on one site. Blank text means the site did not say."""

    model_config = ConfigDict(str_strip_whitespace=True)

    portal: str
    url: str
    external_id: str | None = None
    company: str = ""
    title: str = ""
    location: str = ""
    work_mode: str | None = None
    # As the site says it, such as "Full-time, Contract".
    job_type: str | None = None
    # The latest time it can have been posted, as sites often show only a day.
    posted_at: AwareDatetime | None = None
    deadline_at: date | None = None
    is_priority: bool = False
    # The experience asked for, where search results show it. Only used to sort them out.
    min_years: float | None = None


@dataclass(frozen=True)
class RecordResult:
    job_id: int
    is_new: bool


def normalise_company(name: str) -> str:
    words = normalise(name).split()
    while len(words) > 1 and words[-1] in _COMPANY_SUFFIXES:
        words.pop()
    return " ".join(words)


def normalise_location(location: str) -> str:
    """City only: sites disagree on how much of "Pune, Maharashtra, India" they show."""
    city = normalise(re.sub(r"\(.*?\)", " ", location).split(",")[0])
    return CITY_ALIASES.get(city, city)


def _scoped_external_id(posting: JobPosting) -> str | None:
    external_id = posting.external_id or external_id_from_url(posting.url)
    if external_id and posting.portal not in PORTAL_DOMAINS:
        # Two employers on one ATS can both have a job "JR1".
        return f"{employer_host(posting.url)}:{external_id}"
    return external_id


NO_LONGER_LISTED = "The company no longer lists this job."
# In the notes of an application that was started, since only the user knows whether it was sent.
CLOSED_MEANWHILE = "This job was closed meanwhile."


class JobStore:
    def __init__(self, conn: sqlite3.Connection, repost_window_days: int = 45) -> None:
        self._conn = conn
        self._repost_window = timedelta(days=repost_window_days)

    def record(
        self,
        posting: JobPosting,
        status: JobStatus = JobStatus.DISCOVERED,
        seen_at: datetime | None = None,
    ) -> RecordResult:
        """Save a posting, or link it to the job it duplicates."""
        now = utc_text(seen_at)
        canonical = canonical_url(posting.url)
        external_id = _scoped_external_id(posting)
        site = identify_site(posting.url)

        with transaction(self._conn):
            job_id = self._find_duplicate(posting, canonical, external_id)
            is_new = job_id is None
            if job_id is None:
                job_id = self._insert(posting, status, now)
            else:
                job_id = self._complete(job_id, posting, now)
            self._conn.execute(
                """INSERT INTO job_sources
                     (job_id, portal, ats_type, external_id,
                      url, canonical_url, is_priority, seen_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT DO NOTHING""",
                (
                    job_id,
                    posting.portal,
                    site if site in ATS_DOMAINS else None,
                    external_id,
                    posting.url,
                    canonical,
                    posting.is_priority,
                    now,
                ),
            )
            self._conn.execute(
                """UPDATE job_sources SET seen_at = MAX(seen_at, ?)
                   WHERE canonical_url = ? OR (portal = ? AND external_id = ?)""",
                (now, canonical, posting.portal, external_id),
            )
        return RecordResult(job_id, is_new)

    def not_seen_since(self, job_id: int, since: datetime) -> list[str]:
        """The links of a job, if none of them was seen open after `since`."""
        rows = self._conn.execute(
            "SELECT url, seen_at FROM job_sources WHERE job_id = ? ORDER BY id", (job_id,)
        ).fetchall()
        was_seen = any(row["seen_at"] >= utc_text(since) for row in rows)
        return [] if was_seen else [row["url"] for row in rows]

    def links(self, job_id: int) -> list[str]:
        rows = self._conn.execute("SELECT url FROM job_sources WHERE job_id = ?", (job_id,))
        return [row["url"] for row in rows]

    def started_and_open(self) -> list[int]:
        """Started applications, without those whose job was closed meanwhile."""
        rows = self._conn.execute(
            "SELECT id FROM jobs WHERE status = ? AND instr(COALESCE(notes, ''), ?) = 0",
            (JobStatus.AWAITING_REVIEW, CLOSED_MEANWHILE),
        )
        return [row["id"] for row in rows]

    def mark_seen(self, job_id: int) -> None:
        """Remember that the job was looked at just now."""
        self._conn.execute(
            "UPDATE job_sources SET seen_at = ? WHERE job_id = ?", (utc_text(), job_id)
        )

    def close(self, job_id: int, detail: str) -> None:
        """Leave out a job that nobody can apply to any more, unless the user decided meanwhile."""
        job = self.get(job_id)
        if job["status"] == JobStatus.READY:
            self.set_status(job_id, JobStatus.FAILED, detail=detail)
        if job["status"] != JobStatus.AWAITING_REVIEW:
            return
        notes = [CLOSED_MEANWHILE, *(job["notes"] or "").splitlines()]
        self._conn.execute(
            "UPDATE jobs SET notes = ? WHERE id = ?", ("\n".join(dict.fromkeys(notes)), job_id)
        )

    def get(self, job_id: int) -> sqlite3.Row:
        row: sqlite3.Row | None = self._conn.execute(
            "SELECT * FROM jobs WHERE id = ?", (job_id,)
        ).fetchone()
        if row is None:
            raise KeyError(job_id)
        return row

    def keep_description(self, job_id: int, text: str) -> None:
        """Save a description that was found before anybody opened the job."""
        self._conn.execute(
            "UPDATE jobs SET jd_text = ? WHERE id = ? AND jd_text IS NULL", (text, job_id)
        )

    def find(self, url: str) -> int | None:
        """The job with this link, if it was seen before."""
        row = self._conn.execute(
            "SELECT job_id FROM job_sources WHERE canonical_url = ?", (canonical_url(url),)
        ).fetchone()
        return int(row["job_id"]) if row else None

    def should_process(self, job_id: int, current_filter_hash: str) -> bool:
        """Whether automation may work on this job without the user asking again."""
        job = self.get(job_id)
        if job["status"] == JobStatus.SKIPPED_FILTER:
            return bool(job["filter_hash"] != current_filter_hash)
        return job["status"] in (JobStatus.DISCOVERED, JobStatus.READY)

    def set_status(
        self,
        job_id: int,
        status: JobStatus,
        *,
        reason_code: str | None = None,
        detail: str | None = None,
        filter_hash: str | None = None,
    ) -> None:
        now = utc_text()
        with transaction(self._conn):
            if self.get(job_id)["status"] == JobStatus.APPLIED and status != JobStatus.APPLIED:
                raise ValueError(f"Job {job_id} is already applied.")
            self._conn.execute(
                """UPDATE jobs SET status = ?, reason_code = ?, reason_detail = ?,
                     filter_hash = ?, updated_at = ? WHERE id = ?""",
                (status, reason_code, detail, filter_hash, now, job_id),
            )
            self._add_event(job_id, status, reason_code or detail, now)

    def undo_applied(self, job_id: int) -> None:
        """Only for when the user says that the application was not sent after all."""
        now = utc_text()
        with transaction(self._conn):
            if self.get(job_id)["status"] != JobStatus.APPLIED:
                raise ValueError(f"Job {job_id} is not marked as applied.")
            self._conn.execute(
                "UPDATE jobs SET status = ?, updated_at = ? WHERE id = ?",
                (JobStatus.AWAITING_REVIEW, now, job_id),
            )
            self._add_event(job_id, JobStatus.AWAITING_REVIEW, "not applied after all", now)

    def add_resume(self, job_id: int, base: str, content: str, pdf_path: str, model: str) -> None:
        """Keep a record of the resume that was made for a job."""
        self._conn.execute(
            """INSERT INTO tailored_resumes
                 (job_id, base_resume, content_json, pdf_path, model, created_at)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (job_id, base, content, pdf_path, model, utc_text()),
        )

    def started_today(self, portal: str) -> set[int]:
        """Jobs on this portal whose application was opened since midnight, local time."""
        midnight = datetime.now().astimezone().replace(hour=0, minute=0, second=0, microsecond=0)
        rows = self._conn.execute(
            """SELECT DISTINCT e.job_id FROM job_events e JOIN job_sources s ON s.job_id = e.job_id
               WHERE s.portal = ? AND e.status = ? AND e.created_at >= ?""",
            (portal, JobStatus.AWAITING_REVIEW, utc_text(midnight)),
        )
        return {row["job_id"] for row in rows}

    def waiting(
        self, current_filter_hash: str, oldest: Mapping[str, datetime]
    ) -> list[sqlite3.Row]:
        """Jobs to work on, newest first: one row with a link per job and portal.

        `oldest` is the limit per portal. A company's own list only shows what is still open.
        """
        return self._conn.execute(
            """SELECT j.*, s.portal, s.url
               FROM jobs j JOIN job_sources s ON s.job_id = j.id
               LEFT JOIN json_each(?) oldest ON oldest.key = s.portal
               WHERE (j.status IN (?, ?) OR (j.status = ? AND j.filter_hash IS NOT ?))
                 AND (oldest.value IS NULL OR COALESCE(j.posted_at, j.created_at) > oldest.value)
               GROUP BY j.id, s.portal
               ORDER BY COALESCE(j.posted_at, j.created_at) DESC, j.id""",
            (
                json.dumps({portal: utc_text(since) for portal, since in oldest.items()}),
                JobStatus.DISCOVERED,
                JobStatus.READY,
                JobStatus.SKIPPED_FILTER,
                current_filter_hash,
            ),
        ).fetchall()

    def close_missing(self, portal: str, address: str, open_links: Iterable[str]) -> int:
        """Drop waiting jobs of a company that no longer lists them. Returns how many.

        `address` is what all links of this company start with. A job that is listed again waits
        again.
        """
        still_open = {canonical_url(link) for link in open_links}
        rows = self._conn.execute(
            """SELECT j.id, j.status, s.canonical_url
               FROM jobs j JOIN job_sources s ON s.job_id = j.id
               WHERE (j.status IN (?, ?) OR (j.status = ? AND j.reason_detail = ?))
                 AND s.portal = ? AND substr(s.url, 1, ?) = ?""",
            (
                *(JobStatus.DISCOVERED, JobStatus.READY, JobStatus.FAILED, NO_LONGER_LISTED),
                *(portal, len(address), address),
            ),
        ).fetchall()
        # One job can be listed several times, for example once per city.
        listed = {row["id"] for row in rows if row["canonical_url"] in still_open}
        closed = 0
        for job_id, status in {row["id"]: row["status"] for row in rows}.items():
            if job_id in listed and status == JobStatus.FAILED:
                self.set_status(job_id, JobStatus.DISCOVERED, detail="listed again")
            elif job_id not in listed and status != JobStatus.FAILED:
                self.set_status(job_id, JobStatus.FAILED, detail=NO_LONGER_LISTED)
                closed += 1
        return closed

    def titles_to_search(self, portal: str, titles: list[str], limit: int) -> list[str]:
        """The titles whose last search on this portal is longest ago."""
        rows = self._conn.execute(
            "SELECT title, searched_at FROM searches WHERE portal = ?", (portal,)
        )
        last = {row["title"]: row["searched_at"] for row in rows}
        return sorted(titles, key=lambda title: last.get(title, ""))[:limit]

    def mark_searched(self, portal: str, title: str) -> None:
        self._conn.execute(
            "INSERT OR REPLACE INTO searches (portal, title, searched_at) VALUES (?, ?, ?)",
            (portal, title, utc_text()),
        )

    def count_by_status(self) -> dict[str, int]:
        rows = self._conn.execute(
            "SELECT status, COUNT(*) AS total FROM jobs GROUP BY status ORDER BY status"
        )
        return {row["status"]: row["total"] for row in rows}

    def _find_duplicate(
        self, posting: JobPosting, canonical: str, external_id: str | None
    ) -> int | None:
        row = self._conn.execute(
            """SELECT job_id FROM job_sources
               WHERE canonical_url = ? OR (portal = ? AND external_id = ?)""",
            (canonical, posting.portal, external_id),
        ).fetchone()
        return int(row["job_id"]) if row else self._same_identity(posting)

    def _same_identity(self, posting: JobPosting, but_not: int = 0) -> int | None:
        """A job with the same company, title and city."""
        identity = (
            normalise_company(posting.company),
            normalise(posting.title),
            normalise_location(posting.location),
        )
        if not all(identity):
            return None
        candidates = self._conn.execute(
            """SELECT id, posted_at, deadline_at FROM jobs
               WHERE company_norm = ? AND title_norm = ? AND location_norm = ? AND id != ?
               ORDER BY id DESC""",
            (*identity, but_not),
        )
        return next((int(c["id"]) for c in candidates if not self._is_repost(c, posting)), None)

    def _complete(self, job_id: int, posting: JobPosting, now: str) -> int:
        """Add what was not known yet. If that shows it is another known job, return that one."""
        job = self.get(job_id)
        if posting.company and not job["company"]:
            # Some search results show no company, so a duplicate only shows now.
            other = self._same_identity(posting, but_not=job_id)
            if other is not None and job["status"] in (
                JobStatus.DISCOVERED,
                JobStatus.READY,
                JobStatus.SKIPPED_FILTER,
            ):
                self._merge(job_id, other)
                job_id = other
            elif job["title"] == f"{posting.company} - {posting.title}":
                self._conn.execute(
                    "UPDATE jobs SET title = ?, title_norm = ? WHERE id = ?",
                    (posting.title, normalise(posting.title), job_id),
                )
        self._fill_blanks(job_id, posting, now)
        return job_id

    def _merge(self, job_id: int, other: int) -> None:
        """Make one job out of two. Nobody has worked on the first one yet."""
        for table in ("job_sources", "tailored_resumes"):
            self._conn.execute(
                f"UPDATE {table} SET job_id = ? WHERE job_id = ?",  # noqa: S608 - fixed names
                (other, job_id),
            )
        self._conn.execute("DELETE FROM job_events WHERE job_id = ?", (job_id,))
        self._conn.execute("DELETE FROM jobs WHERE id = ?", (job_id,))

    def _is_repost(self, job: sqlite3.Row, posting: JobPosting) -> bool:
        """Whether the dates show a separate opening. Missing dates prove nothing."""
        deadline = posting.deadline_at
        if job["deadline_at"] and deadline and job["deadline_at"] != deadline.isoformat():
            return True
        if job["posted_at"] and posting.posted_at:
            gap = abs(datetime.fromisoformat(job["posted_at"]) - posting.posted_at)
            return gap > self._repost_window
        return False

    def _insert(self, posting: JobPosting, status: JobStatus, now: str) -> int:
        cursor = self._conn.execute(
            """INSERT INTO jobs
                 (company, title, location, company_norm, title_norm, location_norm,
                  work_mode, job_type, posted_at, deadline_at, status, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (*self._details(posting), status, now, now),
        )
        job_id = cursor.lastrowid
        if job_id is None:
            raise RuntimeError("SQLite returned no row ID.")
        self._add_event(job_id, status, None, now)
        return job_id

    def _fill_blanks(self, job_id: int, posting: JobPosting, now: str) -> None:
        self._conn.execute(
            """UPDATE jobs SET
                 company = COALESCE(NULLIF(company, ''), ?),
                 title = COALESCE(NULLIF(title, ''), ?),
                 location = COALESCE(NULLIF(location, ''), ?),
                 company_norm = COALESCE(NULLIF(company_norm, ''), ?),
                 title_norm = COALESCE(NULLIF(title_norm, ''), ?),
                 location_norm = COALESCE(NULLIF(location_norm, ''), ?),
                 work_mode = COALESCE(work_mode, ?),
                 job_type = COALESCE(job_type, ?),
                 posted_at = NULLIF(MAX(COALESCE(posted_at, ''), COALESCE(?, '')), ''),
                 deadline_at = COALESCE(deadline_at, ?),
                 updated_at = ?
               WHERE id = ?""",
            (*self._details(posting), now, job_id),
        )

    @staticmethod
    def _details(posting: JobPosting) -> tuple[str | None, ...]:
        return (
            posting.company,
            posting.title,
            posting.location,
            normalise_company(posting.company),
            normalise(posting.title),
            normalise_location(posting.location),
            posting.work_mode,
            posting.job_type or None,
            utc_text(posting.posted_at) if posting.posted_at else None,
            posting.deadline_at.isoformat() if posting.deadline_at else None,
        )

    def _add_event(self, job_id: int, status: JobStatus, detail: str | None, now: str) -> None:
        self._conn.execute(
            "INSERT INTO job_events (job_id, status, detail, created_at) VALUES (?, ?, ?, ?)",
            (job_id, status, detail, now),
        )
