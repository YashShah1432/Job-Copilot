import sqlite3
from datetime import UTC, datetime, timedelta

import pytest

from job_copilot.core.budget import DailyBudgetReachedError
from job_copilot.core.filters import Reason, Verdict
from job_copilot.core.jobs import JobPosting, JobStatus, JobStore
from job_copilot.core.requirements import (
    AnyOfSkills,
    EducationNeeds,
    Experience,
    Notice,
    Requirements,
    Workplace,
    drop_unsupported,
)
from job_copilot.core.settings import Config, Profile
from job_copilot.core.verifier import JobVerifier, saved_verdict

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


DEV = Profile(years_experience=1, skills=["Python", "SQL"], current_location="Pune")
WANTED = Config(job_titles=["Software Engineer"])


def judged(
    db: sqlite3.Connection,
    needs: Requirements,
    text: str,
    title: str = "Software Engineer",
    config: Config = WANTED,
) -> Verdict:
    return JobVerifier(db, config, DEV, Reader(needs)).verify(add_job(db, title=title), text)


def skills(*names: str) -> Requirements:
    return Requirements(required_skills=[AnyOfSkills(any_of=[name]) for name in names])


def test_skills_that_seem_to_be_missing_are_looked_up_once_it_matters(
    db: sqlite3.Connection,
) -> None:
    profile = Profile(skills=["Excel"], years_experience=1)
    asked: list[list[str]] = []

    def learn(wanted: list[str]) -> bool:
        asked.append(wanted)
        is_new = "vlookup" not in profile.related and "VLOOKUP" in wanted
        profile.related = {"vlookup": "Excel"}
        return is_new

    reader = Reader(skills("VLOOKUP"))
    verifier = JobVerifier(db, Config(job_titles=["Software Engineer"]), profile, reader, learn)
    job_id, text = add_job(db), "We need VLOOKUP. " * 30
    assert verifier.verify(job_id, text).passed
    assert asked == [["VLOOKUP"]]
    assert reader.calls == 1

    asked.clear()
    senior = skills("Graph theory")
    senior.experience = Experience(min_years=9, quote="9 years")
    other = JobVerifier(db, Config(), profile, Reader(senior), learn)
    assert not other.verify(add_job(db, 2), "We need 9 years and graph theory. " * 30).passed
    assert asked == []  # too senior anyway


EMPTY = [
    # Real ones: from Naukri, and from adverts on LinkedIn that only collect resumes.
    "Role & responsibilities\nPreferred candidate profile\nPerks and benefits\n\nExperience: 0 to 2"
    " years",
    "Software Engineer\nCompany: JobSphere\nLocation: Remote\nEmployment Type: Full-Time\n"
    "Compensation: Performance-Based, up to ₹45000/-",
    "Job description",
    "...",
]


@pytest.mark.parametrize("text", EMPTY)
def test_a_posting_without_a_description_is_skipped_for_free(
    db: sqlite3.Connection, text: str
) -> None:
    reader = Reader()
    verdict = JobVerifier(db, WANTED, DEV, reader).verify(add_job(db), text)
    assert verdict.reason is Reason.NO_DESCRIPTION
    assert reader.calls == 0


def test_a_short_description_is_still_one(db: sqlite3.Connection) -> None:
    text = "Skills: Python, SQL and data pipelines for our customers.\nExperience: 0 to 1 years"
    assert judged(db, skills("Python"), text).passed


def test_a_posting_that_states_nothing_is_skipped(db: sqlite3.Connection) -> None:
    text = "We are a fast growing company with a great team. " * 20
    assert judged(db, Requirements(), text).reason is Reason.NOTHING_STATED


@pytest.mark.parametrize(
    "needs",
    [
        skills("Python"),
        Requirements(experience=Experience(min_years=0, quote="Freshers welcome")),
        Requirements(education=EducationNeeds(minimum_degree=None, quote="Any graduate")),
        Requirements(notice=Notice(max_days=30, quote="30 days")),
    ],
)
def test_one_stated_fact_is_enough(db: sqlite3.Connection, needs: Requirements) -> None:
    assert judged(db, needs, "We are a fast growing company with a great team. " * 20).passed


def test_a_low_match_is_skipped_with_its_reasons(db: sqlite3.Connection) -> None:
    # Half of the skills and an unusual title, in another city.
    needs = skills("Python", "Java")
    config = Config(job_titles=["Software Engineer"], min_match_percent=80)
    verdict = judged(db, needs, "Python and Java. " * 30, config=config)
    assert verdict.reason is Reason.LOW_MATCH
    assert "you want 80%" in verdict.detail
    assert "Missing: Java" in verdict.detail
    assert judged(db, needs, "Python and Java. " * 30).passed
    everything = config.model_copy(update={"min_match_percent": 0})
    assert judged(db, needs, "Python and Java. " * 30, config=everything).passed


@pytest.mark.parametrize(
    ("title", "passes"),
    [
        ("Software Engineer (2-5 Years)", False),
        ("Software Engineer | 3+ yrs", False),
        ("Software Engineer (0-2 Years)", True),
        ("Software Engineer, 1 year", True),
    ],
)
def test_years_in_the_title_are_compared_with_the_users_own(
    db: sqlite3.Connection, title: str, passes: bool
) -> None:
    config = Config(job_titles=["Software Engineer"], max_experience=3)
    verdict = judged(db, skills("Python"), "Python all day. " * 30, title, config)
    assert verdict.passed is passes
    if not passes:
        assert verdict.reason is Reason.EXPERIENCE_MISMATCH
        assert "you have 1" in verdict.detail


def test_known_jobs_follow_new_rules_without_being_read_again(db: sqlite3.Connection) -> None:
    text = "Python and Java. " * 30
    job_id, unread = add_job(db), add_job(db, 2, "Software Engineer, Search")
    assert JobVerifier(db, WANTED, DEV, Reader(skills("Python", "Java"))).verify(job_id, text)
    store = JobStore(db)
    store.keep_description(unread, "Never read by the AI. " * 30)

    def refuse(_: str) -> Requirements:
        raise AssertionError("It was read again.")

    def judge(percent: int) -> int:
        config = WANTED.model_copy(update={"min_match_percent": percent})
        return JobVerifier(db, config, DEV, refuse).check_again()

    assert judge(90) == 1
    assert (store.get(job_id)["status"], store.get(job_id)["reason_code"]) == (
        "SKIPPED_FILTER",
        "LOW_MATCH",
    )
    assert judge(90) == 0  # nothing changed since
    assert judge(80) == 0
    assert "you want 80%" in store.get(job_id)["reason_detail"]
    assert judge(50) == 1
    assert store.get(job_id)["status"] == "READY"
    assert store.get(unread)["status"] == "DISCOVERED"


def test_age_does_not_replace_the_real_reason(db: sqlite3.Connection) -> None:
    text, needs = "Python and Java. " * 30, skills("Python", "Java", "Rust")
    wanted = WANTED.model_copy(update={"posted_within_hours": 24})
    store = JobStore(db)
    ids = [add_job(db, number, f"Software Engineer, Team {number}") for number in (1, 2)]
    JobVerifier(db, wanted, DEV, Reader(needs)).verify(ids[0], text)
    old = (datetime.now(UTC) - timedelta(days=9)).isoformat()
    db.execute("UPDATE jobs SET posted_at = ?", (old,))
    JobVerifier(db, wanted, DEV, Reader(needs)).verify(ids[1], text)
    config = wanted.model_copy(update={"min_match_percent": 10})
    JobVerifier(db, config, DEV, Reader(needs)).check_again()
    reasons = [store.get(number)["reason_code"] for number in ids]
    assert reasons == ["SKILLS_MISMATCH", "TOO_OLD"]


def test_a_started_application_to_a_closed_job_is_only_marked(db: sqlite3.Connection) -> None:
    """It may have been sent, which only the user knows."""
    job_id, store = add_job(db), JobStore(db)
    store.set_status(job_id, JobStatus.AWAITING_REVIEW)
    assert store.started_and_open() == [job_id]
    store.close(job_id, "This job is closed.")
    assert store.get(job_id)["status"] == JobStatus.AWAITING_REVIEW
    assert saved_verdict(store.get(job_id), WANTED, DEV).reason is Reason.CLOSED
    assert store.started_and_open() == []
    store.set_status(job_id, JobStatus.APPLIED)  # the user said so while a check was going on
    store.close(job_id, "This job is closed.")
    assert store.get(job_id)["status"] == JobStatus.APPLIED
