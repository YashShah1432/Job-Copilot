"""Check a job against the filters and profile, and save the result."""

import sqlite3
from collections.abc import Callable, Sequence
from datetime import UTC, datetime

from pydantic import ValidationError

from job_copilot.core.database import transaction
from job_copilot.core.filters import Listing, Verdict, check_listing, check_requirements
from job_copilot.core.jobs import JobStatus, JobStore
from job_copilot.core.requirements import Requirements
from job_copilot.core.settings import Config, Profile, filter_hash

ReadJd = Callable[[str], Requirements]


def assess(
    listing: Listing, jd_text: str, config: Config, profile: Profile, read_jd: ReadJd
) -> Verdict:
    """Run the free checks, then read the JD and check the rest."""
    if not jd_text.strip():
        raise ValueError("The job description is empty.")
    verdict = check_listing(listing, jd_text, config, datetime.now(UTC))
    if not verdict.passed:
        return verdict
    return check_requirements(listing, read_jd(jd_text), config, profile, jd_text)


def saved_verdict(job: sqlite3.Row, config: Config, profile: Profile) -> Verdict:
    """Whether a job that was read before suits the user as the settings are now. Free.

    Its age does not count, since this is for applications that were started.
    """
    listing = Listing(job["company"], job["title"], job["location"], job["work_mode"])
    text = job["jd_text"] or ""
    verdict = check_listing(listing, text, config, datetime.now(UTC))
    needs = _load_requirements(job["requirements_json"])
    if not verdict.passed or needs is None:
        return verdict
    return check_requirements(listing, needs, config, profile, text)


def _load_requirements(saved: str | None) -> Requirements | None:
    try:
        return Requirements.model_validate_json(saved) if saved else None
    except ValidationError:  # saved by an older version
        return None


class JobVerifier:
    def __init__(
        self, conn: sqlite3.Connection, config: Config, profile: Profile, read_jd: ReadJd
    ) -> None:
        self._conn = conn
        self._store = JobStore(conn, config.repost_window_days)
        self._config = config
        self._profile = profile
        self._read_jd = read_jd
        self.filter_hash = filter_hash(config, profile)

    def _listing(self, job: sqlite3.Row) -> Listing:
        return Listing(
            company=job["company"],
            title=job["title"],
            location=job["location"],
            work_mode=job["work_mode"],
            posted_at=datetime.fromisoformat(job["posted_at"]) if job["posted_at"] else None,
        )

    def _config_for(self, job_id: int) -> Config:
        sites = self._conn.execute("SELECT portal FROM job_sources WHERE job_id = ?", (job_id,))
        return self._config.for_sites(row["portal"] for row in sites)

    def first_look(self, job_id: int, jd_text: str) -> Verdict:
        """The free checks only. Nothing is saved."""
        listing = self._listing(self._store.get(job_id))
        return check_listing(listing, jd_text, self._config_for(job_id), datetime.now(UTC))

    def verify(self, job_id: int, jd_text: str, notes: Sequence[str] = ()) -> Verdict:
        """Mark the job READY or SKIPPED_FILTER. If the AI fails, its status does not change.

        `notes` are kept with the job, before those of the check.
        """
        job = self._store.get(job_id)
        if job["status"] == JobStatus.APPLIED:
            raise ValueError(f"Job {job_id} is already applied.")
        listing = self._listing(job)

        def read_and_save(text: str) -> Requirements:
            needs = self._saved_requirements(text) or self._read_jd(text)
            self._conn.execute(
                "UPDATE jobs SET jd_text = ?, requirements_json = ? WHERE id = ?",
                (text, needs.model_dump_json(), job_id),
            )
            return needs

        config = self._config_for(job_id)
        verdict = assess(listing, jd_text, config, self._profile, read_and_save)
        verdict.notes[:0] = notes
        with transaction(self._conn):
            self._conn.execute(
                "UPDATE jobs SET jd_text = ?, notes = ? WHERE id = ?",
                (jd_text, "\n".join(verdict.notes) or None, job_id),
            )
            self._store.set_status(
                job_id,
                JobStatus.READY if verdict.passed else JobStatus.SKIPPED_FILTER,
                reason_code=verdict.reason,
                detail=verdict.detail or None,
                filter_hash=self.filter_hash,
            )
        return verdict

    def requirements(self, job_id: int) -> Requirements:
        """What the job asks for. Reads the JD if a free check had already ruled the job out."""
        jd_text: str = self._store.get(job_id)["jd_text"]
        if saved := self._saved_requirements(jd_text):
            return saved
        needs = self._read_jd(jd_text)
        self._conn.execute(
            "UPDATE jobs SET requirements_json = ? WHERE id = ?", (needs.model_dump_json(), job_id)
        )
        return needs

    def _saved_requirements(self, jd_text: str) -> Requirements | None:
        """The earlier reading of the same JD, so it is paid for only once."""
        row = self._conn.execute(
            """SELECT requirements_json FROM jobs
               WHERE jd_text = ? AND requirements_json IS NOT NULL ORDER BY id DESC LIMIT 1""",
            (jd_text,),
        ).fetchone()
        return _load_requirements(row["requirements_json"]) if row else None
