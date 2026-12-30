"""How well a job fits, worked out without AI."""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from job_copilot.core.filters import asks_for
from job_copilot.core.match_score import best_first, match, says_little
from job_copilot.core.requirements import AnyOfSkills, Experience, Requirements
from job_copilot.core.settings import Config, Profile

NOW = datetime(2026, 12, 28, 12, tzinfo=UTC)
CONFIG = Config(job_titles=["AI Engineer", "Data Analyst"], preferred_locations=["Pune", "Mumbai"])
PROFILE = Profile(
    skills=["Python", "React.js", "SQL", "LLMs"], years_experience=1, current_location="Pune"
)


def job(needs: Requirements | None = None, **changes: Any) -> dict[str, Any]:
    return {
        "id": 1,
        "title": "AI Engineer",
        "location": "Pune",
        "work_mode": None,
        "posted_at": NOW.isoformat(),
        "created_at": NOW.isoformat(),
        "jd_text": None,
        "requirements_json": needs.model_dump_json() if needs else None,
        **changes,
    }


def wants(*skills: str, years: float | None = None) -> Requirements:
    return Requirements(
        required_skills=[AnyOfSkills(any_of=skill.split("/")) for skill in skills],
        experience=Experience(min_years=years),
    )


def score(row: dict[str, Any]) -> int:
    return match(row, CONFIG, PROFILE).percent


def test_a_job_that_fits_in_every_way_is_a_full_match() -> None:
    found = match(job(wants("Python", "React/Angular", years=1)), CONFIG, PROFILE)
    assert found.percent == 100
    assert not found.is_estimate
    assert found.reasons[0] == "You have all 2 required skills."


def test_missing_skills_count_most_and_are_named() -> None:
    found = match(job(wants("Python", "Java", "Go/Rust", "SQL")), CONFIG, PROFILE)
    assert found.reasons[0] == "You have 2 of 4 required skills. Missing: Java, Go or Rust."
    assert 60 < found.percent < 80
    others = [
        job(wants("Python", "SQL"), title="AI Engineer, Search Platform"),
        job(wants("Python", "SQL"), location="Mumbai"),
        job(wants("Python", "SQL", years=3)),
    ]
    assert all(found.percent < score(other) < 100 for other in others)


def test_waiting_does_not_lower_a_match() -> None:
    old = job(wants("Python"), posted_at=(NOW - timedelta(days=20)).isoformat())
    assert score(old) == score(job(wants("Python")))


def test_an_unread_job_gets_an_estimate() -> None:
    unread = match(job(), CONFIG, PROFILE)
    assert unread.is_estimate
    assert unread.reasons[0] == "The description has not been checked yet."
    # The text of a company's own site is there before anybody reads the job.
    named = match(job(jd_text="We use Python, SQL and LLMs with ReactJS."), CONFIG, PROFILE)
    assert named.is_estimate
    assert named.reasons[0] == "The description names 4 of your skills."
    strange = match(job(jd_text="Welding and forklifts."), CONFIG, PROFILE)
    assert strange.percent < unread.percent < named.percent


@pytest.mark.parametrize("text", ["ReactJS", "React.js", "React", "react js"])
def test_react_is_known_under_all_its_names(text: str) -> None:
    assert asks_for(f"You know {text} well.", "React.js")
    assert asks_for(f"You know {text} well.", "React")
    assert not asks_for("You know Angular and JS.", "React.js")


def test_remote_work_needs_no_move() -> None:
    needs = wants("Python")
    assert score(job(needs, location="Remote")) == score(job(needs)) == 100
    assert score(job(needs, location="Delhi", work_mode="Remote")) == 100


def test_a_title_that_is_not_wanted_counts_against_a_job() -> None:
    assert score(job(wants("Python"), title="Clerk")) == 80


@pytest.mark.parametrize("broken", ["{", '{"unknown": 1}'])
def test_a_reading_by_an_older_version_is_left_out(broken: str) -> None:
    assert match(job(requirements_json=broken), CONFIG, PROFILE).is_estimate


def test_an_almost_empty_description_comes_last() -> None:
    text = "AI Engineer\nRemote\nPay: up to 35,000"
    advert = job(Requirements(), jd_text=text, work_mode="Remote")
    found = match(advert, CONFIG, PROFILE)
    assert found.reasons[0].startswith("The description is almost empty.")
    assert says_little(advert)
    weak = job(wants("Python", "Java", "Go", "Rust"), jd_text="x" * 400)
    assert found.percent < score(weak)
    # A short text that names skills says enough.
    assert not says_little(job(wants("Python"), jd_text="We need Python."))
    assert not says_little(job(jd_text=None))


def test_a_job_without_stated_skills_is_neither_good_nor_bad() -> None:
    found = match(job(Requirements(), jd_text="x" * 400), CONFIG, PROFILE)
    assert found.reasons[0] == "The description does not say which skills are required."
    assert 60 < found.percent < 90


def test_the_best_match_comes_first_and_the_newest_of_equal_ones() -> None:
    rows = [
        job(wants("Java"), id=1),
        job(wants("Python"), id=2),
        job(wants("Python"), id=3),
        job(id=4),
    ]
    ordered = best_first(rows, CONFIG, PROFILE)
    assert [row["id"] for row, _ in ordered] == [2, 3, 4, 1]


def test_an_empty_profile_does_not_break_anything() -> None:
    found = match(job(wants("Python"), location="", title=""), Config(), Profile())
    assert 0 <= found.percent <= 100
