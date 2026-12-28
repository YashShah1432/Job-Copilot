import sqlite3
from datetime import UTC, datetime, timedelta

import pytest

from job_copilot.core.budget import DailyBudgetReachedError
from job_copilot.core.filters import Reason
from job_copilot.core.jobs import JobPosting, JobStatus, JobStore
from job_copilot.core.requirements import (
    AnyOfSkills,
    Experience,
    Requirements,
    Workplace,
    drop_unsupported,
)
from job_copilot.core.settings import Config, Profile
from job_copilot.core.verifier import JobVerifier

JD = "We need 3+ years of experience – with Python."
NEEDS = Requirements(experience=Experience(min_years=3, quote="3+ years of experience"))


class Reader:
    """Stands in for the AI and counts its calls."""

    def __init__(self, answer: Requirements = NEEDS) -> None:
        self.answer = answer
        self.calls = 0

    def __call__(self, jd_text: str) -> Requirements:
        self.calls += 1
        return self.answer


def add_job(db: sqlite3.Connection, number: int = 1, title: str = "Software Engineer") -> int:
    url = f"https://www.linkedin.com/jobs/view/{number}"
    return JobStore(db).record(JobPosting(portal="linkedin", url=url, title=title)).job_id


def test_claims_without_support_in_the_jd_are_dropped() -> None:
    claimed = Requirements(
        experience=Experience(min_years=10, quote="10 years of COBOL"),
        required_skills=[AnyOfSkills(any_of=["Python", "Rust"]), AnyOfSkills(any_of=["Go"])],
    )
    kept = drop_unsupported(claimed, JD)
    assert kept.experience == Experience()
    assert kept.required_skills == [AnyOfSkills(any_of=["Python"])]
    # Dashes and spacing may differ from the original.
    loose = Requirements(
        experience=Experience(min_years=3, quote="3+ years of experience - with  python")
    )
    assert drop_unsupported(loose, JD) == loose


def test_a_place_named_in_the_jd_needs_no_quote() -> None:
    claimed = Requirements(workplace=Workplace(work_mode="Remote", locations=["Pune", "Paris"]))
    kept = drop_unsupported(claimed, "Location: Pune")
    assert kept.workplace == Workplace(locations=["Pune"])


def test_skip_is_saved_and_rechecked_only_after_a_change(db: sqlite3.Connection) -> None:
    job_id, reader = add_job(db), Reader()
    profile = Profile(years_experience=1)
    verdict = JobVerifier(db, Config(), profile, reader).verify(job_id, JD)
    assert not verdict.passed

    store = JobStore(db)
    job = store.get(job_id)
    assert (job["status"], job["reason_code"]) == ("SKIPPED_FILTER", "EXPERIENCE_MISMATCH")
    assert "3+ years of experience" in job["reason_detail"]

    changed = JobVerifier(db, Config(), Profile(years_experience=4), reader)
    assert store.should_process(job_id, changed.filter_hash)
    assert changed.verify(job_id, JD).passed
    assert store.get(job_id)["status"] == "READY"
    # The JD did not change, so it was read, and paid for, only once.
    assert reader.calls == 1


def test_free_checks_run_before_the_paid_one(db: sqlite3.Connection) -> None:
    reader = Reader()
    config = Config(job_titles=["Data Analyst"])
    assert not JobVerifier(db, config, Profile(), reader).verify(add_job(db), JD).passed
    assert reader.calls == 0


def test_budget_stop_leaves_the_job_waiting(db: sqlite3.Connection) -> None:
    def blocked(jd_text: str) -> Requirements:
        raise DailyBudgetReachedError("limit")

    job_id = add_job(db)
    with pytest.raises(DailyBudgetReachedError):
        JobVerifier(db, Config(), Profile(), blocked).verify(job_id, JD)
    assert JobStore(db).get(job_id)["status"] == "DISCOVERED"


def test_refuses_empty_jd_and_applied_jobs(db: sqlite3.Connection) -> None:
    job_id, reader = add_job(db), Reader()
    verifier = JobVerifier(db, Config(), Profile(), reader)
    with pytest.raises(ValueError, match="empty"):
        verifier.verify(job_id, "  \n")
    JobStore(db).set_status(job_id, JobStatus.APPLIED)
    with pytest.raises(ValueError, match="already applied"):
        verifier.verify(job_id, JD)
    assert reader.calls == 0


@pytest.mark.parametrize(
    ("more", "passes"),
    [
        ("(exceptional builders with 1 to 2 years will also be considered)", True),
        ("Candidates with 1+ yrs of experience are also welcome.", True),
        ("Strong candidates with 1 year of experience can apply.", True),
        ("Freshers can also apply.", True),
        ("Recent graduates are encouraged to apply!", True),
        ("Candidates with 1 year of experience will not be considered.", False),
        ("Freshers, please do not apply.", False),
        ("Not open to freshers. All others are welcome to apply.", False),
        ("1 year of Docker will also be considered a plus.", False),
        ("A career gap of up to 1 year will also be considered.", False),
        ("People with 2 years of experience are also welcome.", False),
        ("Freshers on our team learn fast.\nApply today, everyone is welcome.", False),
    ],
)
def test_an_advert_can_also_take_people_with_less_experience(
    db: sqlite3.Connection, more: str, passes: bool
) -> None:
    profile = Profile(years_experience=1)
    job_id = add_job(db)
    verdict = JobVerifier(db, Config(), profile, Reader()).verify(job_id, f"{JD} {more}")
    assert verdict.passed == passes
    assert any("less experience" in note for note in verdict.notes) == passes


def test_the_age_limit_is_the_one_of_the_jobs_own_site(db: sqlite3.Connection) -> None:
    config = Config(posted_within_hours=24, posted_within_hours_by_site={"unstop": 48})
    verifier = JobVerifier(db, config, Profile(years_experience=4), Reader())
    posted = datetime.now(UTC) - timedelta(hours=30)
    links = {
        "linkedin": "https://www.linkedin.com/jobs/view/1",
        "unstop": "https://unstop.com/jobs/a-1",
    }
    for portal, link in links.items():
        job = JobPosting(portal=portal, url=link, title=f"Engineer {portal}", posted_at=posted)
        verdict = verifier.verify(JobStore(db).record(job).job_id, JD)
        assert verdict.reason == (None if portal == "unstop" else Reason.TOO_OLD)


def test_experience_without_a_number_is_not_a_number_of_years() -> None:
    guessed = Requirements(experience=Experience(min_years=3, quote="experience with Python"))
    assert drop_unsupported(guessed, "Needs experience with Python.").experience == Experience()
