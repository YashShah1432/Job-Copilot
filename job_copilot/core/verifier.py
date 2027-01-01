"""Check a job against the filters and profile, and save the result."""

import sqlite3
from collections.abc import Callable, Sequence
from datetime import UTC, datetime

from pydantic import ValidationError

from job_copilot.core.database import transaction
from job_copilot.core.filters import (
    Listing,
    Reason,
    Verdict,
    check_listing,
    check_requirements,
    missing_skills,
)
from job_copilot.core.jobs import CLOSED_MEANWHILE, JobStatus, JobStore
from job_copilot.core.match_score import (
    has_no_description,
    match,
    states_nothing,
)
from job_copilot.core.requirements import Requirements
from job_copilot.core.settings import Config, Profile, filter_hash

ReadJd = Callable[[str], Requirements]
# Finds out which wanted skills the user's own cover. Returns whether there are more of them now.
Learn = Callable[[list[str]], bool]
READ_THERE = "Checked with the description on"
NOT_READ_THERE = "So only the portal's text was checked."
_NO_DESCRIPTION = "The posting has no description, only facts such as the place or the pay."


def assess(
    listing: Listing, jd_text: str, config: Config, profile: Profile, read_jd: ReadJd
) -> Verdict:
    """Run the free checks, then read the JD and check the rest."""
    if not jd_text.strip():
        raise ValueError("The job description is empty.")
    verdict = _free_checks(listing, jd_text, config)
    if not verdict.passed:
        return verdict
    return _judge(listing, read_jd(jd_text), jd_text, config, profile)


def _free_checks(listing: Listing, jd_text: str, config: Config) -> Verdict:
    verdict = check_listing(listing, jd_text, config, datetime.now(UTC))
    if verdict.passed and jd_text.strip() and has_no_description(listing.title, jd_text):
        return Verdict(Reason.NO_DESCRIPTION, _NO_DESCRIPTION)
    return verdict


def _judge(
    listing: Listing, needs: Requirements, jd_text: str, config: Config, profile: Profile
) -> Verdict:
    """Everything that depends on what the description asks for."""
    verdict = check_requirements(listing, needs, config, profile, jd_text)
    if not verdict.passed:
        return verdict
    if states_nothing(needs):
        nothing = "It names no skills, no experience, no education and no notice period."
        return Verdict(Reason.NOTHING_STATED, nothing, verdict.notes)
    if not profile.skills:
        return verdict  # without them the score says nothing
    job = {
        "title": listing.title,
        "location": listing.location,
        "work_mode": listing.work_mode,
        "jd_text": jd_text,
        "requirements_json": needs.model_dump_json(),
    }
    found = match(job, config, profile)
    if found.percent < config.min_match_percent:
        low = f"It matches you by {found.percent}%, and you want {config.min_match_percent}%."
        return Verdict(Reason.LOW_MATCH, " ".join([low, *found.reasons]), verdict.notes)
    return verdict


def saved_verdict(job: sqlite3.Row, config: Config, profile: Profile) -> Verdict:
    """Whether a job that was read before suits the user as the settings are now. Free.

    Its age does not count, since this is for applications that were started.
    """
    if CLOSED_MEANWHILE in (job["notes"] or "").splitlines():
        return Verdict(Reason.CLOSED, CLOSED_MEANWHILE)
    listing = Listing(
        job["company"], job["title"], job["location"], job["work_mode"], job_type=job["job_type"]
    )
    text = job["jd_text"] or ""
    verdict = _free_checks(listing, text, config)
    needs = _load_requirements(job["requirements_json"])
    if not verdict.passed or needs is None:
        return verdict
    return _judge(listing, needs, text, config, profile)


def source_notes(job: sqlite3.Row) -> list[str]:
    """The notes on which text was checked, to keep them when the job is checked again."""
    lines = (job["notes"] or "").splitlines()
    return [x for x in lines if x.startswith(READ_THERE) or x.endswith(NOT_READ_THERE)]


def _load_requirements(saved: str | None) -> Requirements | None:
    try:
        return Requirements.model_validate_json(saved) if saved else None
    except ValidationError:  # saved by an older version
        return None


class JobVerifier:
    def __init__(
        self,
        conn: sqlite3.Connection,
        config: Config,
        profile: Profile,
        read_jd: ReadJd,
        learn: Learn = lambda _: False,
    ) -> None:
        self._conn = conn
        self._store = JobStore(conn, config.repost_window_days)
        self._config = config
        self._profile = profile
        self._read_jd = read_jd
        self._learn = learn
        self.filter_hash = filter_hash(config, profile)

    def _listing(self, job: sqlite3.Row) -> Listing:
        return Listing(
            company=job["company"],
            title=job["title"],
            location=job["location"],
            work_mode=job["work_mode"],
            posted_at=datetime.fromisoformat(job["posted_at"]) if job["posted_at"] else None,
            job_type=job["job_type"],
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
        by_skills = verdict.passed or verdict.reason in (Reason.SKILLS_MISMATCH, Reason.LOW_MATCH)
        if by_skills and self.learn_skills(job_id):
            verdict = assess(listing, jd_text, config, self._profile, read_and_save)
        verdict.notes[:0] = notes
        self._save(job_id, jd_text, verdict)
        return verdict

    def learn_skills(self, job_id: int) -> bool:
        """Look whether the user's skills cover those that seem to be missing for this job."""
        needs = _load_requirements(self._store.get(job_id)["requirements_json"])
        groups = needs.required_skills if needs else []
        lacking = [group for group in groups if missing_skills([group], self._profile)]
        return self._learn([skill for group in lacking for skill in group.any_of])

    def _save(self, job_id: int, jd_text: str, verdict: Verdict) -> None:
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

    def check_again(self) -> int:
        """Apply the settings and rules as they are now to jobs that were read before.

        Free, since nothing is read again. A job's age only counts if it was the reason before: old
        jobs are not shown anyway, and Insights needs the real reasons. Returns how many changed.
        """
        rows = self._conn.execute(
            """SELECT * FROM jobs WHERE status IN (?, ?) AND filter_hash IS NOT ?
               AND jd_text IS NOT NULL""",
            (JobStatus.READY, JobStatus.SKIPPED_FILTER, self.filter_hash),
        ).fetchall()
        changed = 0
        for job in rows:
            text = job["jd_text"]
            verdict = saved_verdict(job, self._config, self._profile)
            if job["reason_code"] == Reason.TOO_OLD and verdict.passed:
                verdict = self.first_look(job["id"], text)
            if verdict.passed and _load_requirements(job["requirements_json"]) is None:
                continue  # nobody has read it yet, so the next check does
            if (job["reason_code"] or None) == verdict.reason:
                self._conn.execute(
                    "UPDATE jobs SET reason_detail = ?, filter_hash = ? WHERE id = ?",
                    (verdict.detail or None, self.filter_hash, job["id"]),
                )
                continue
            verdict.notes[:0] = source_notes(job)
            self._save(job["id"], text, verdict)
            changed += 1
        return changed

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
