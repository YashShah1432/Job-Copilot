"""What the saved jobs tell: which skills are missing, and what leads to answers."""

import sqlite3
from itertools import count
from typing import Any

import pytest

from job_copilot.core.filters import Reason
from job_copilot.core.insights import insights, kind_of_job
from job_copilot.core.jobs import JobPosting, JobStatus, JobStore
from job_copilot.core.replies import ReplyKind, ReplyStore
from job_copilot.core.requirements import AnyOfSkills, Requirements
from job_copilot.core.settings import Config, Profile

PROFILE = Profile(skills=["Python", "React", "SQL"])
CONFIG = Config(min_skill_match=0.75)
_numbers = count(1)


def add(conn: sqlite3.Connection, skills: list[str], status: JobStatus, **more: Any) -> int:
    """A checked job. "Java/Go" is one required skill with two alternatives."""
    number = next(_numbers)
    title, portal = more.get("title", f"AI Engineer {number}"), more.get("portal", "linkedin")
    link = f"https://jobs.example.com/{number}"
    store = JobStore(conn)
    job_id = store.record(JobPosting(portal=portal, url=link, title=title, company="Acme")).job_id
    needs = Requirements(required_skills=[AnyOfSkills(any_of=s.split("/")) for s in skills])
    conn.execute(
        "UPDATE jobs SET requirements_json = ?, jd_text = ? WHERE id = ?",
        (needs.model_dump_json(), " ".join(skills), job_id),
    )
    store.set_status(job_id, status, reason_code=more.get("reason"))
    return job_id


def test_the_most_useful_missing_skill_comes_first(db: sqlite3.Connection) -> None:
    left_out, skills = JobStatus.SKIPPED_FILTER, Reason.SKILLS_MISMATCH
    # With Docker, 3 of 4 skills are there, which is enough.
    add(db, ["Python", "SQL", "Docker", "Kafka"], left_out, reason=skills)
    add(db, ["Python", "Java/Go"], left_out, reason=skills)
    add(db, ["AWS", "Kafka", "Spark"], left_out, reason=skills)
    add(db, ["ReactJS", "Python", "Amazon Web Services", "SQL"], JobStatus.READY)
    # Out of reach for another reason, so no skill would help.
    add(db, ["Terraform"], left_out, reason=Reason.SENIORITY_TAG)

    found = insights(db, CONFIG, PROFILE)
    gaps = {gap.skill: (gap.jobs, gap.opens) for gap in found.gaps}
    assert found.jobs_read == 4
    assert gaps == {
        **{"Kafka": (2, 1), "Docker": (1, 1), "Go": (1, 1), "Java": (1, 1)},
        **{"AWS": (2, 0), "Spark": (1, 0)},
    }
    assert found.gaps[0].skill == "Kafka"
    assert [(s.skill, s.jobs) for s in found.strengths] == [("Python", 3), ("SQL", 2), ("React", 1)]
    assert found.left_out == [("SKILLS_MISMATCH", 3), ("SENIORITY_TAG", 1)]


def test_results_are_counted_per_site_and_kind(db: sqlite3.Connection) -> None:
    replies = ReplyStore(db)
    good = add(db, [], JobStatus.APPLIED, portal="hirist", title="Data Analyst")
    refused = add(db, [], JobStatus.APPLIED, title="ML Engineer")
    silent = add(db, [], JobStatus.APPLIED, title="GenAI Developer")
    add(db, [], JobStatus.DISCOVERED, title="React Developer")
    replies.set_by_user(good, ReplyKind.INTERVIEW)
    replies.set_by_user(refused, ReplyKind.REJECTED)
    replies.set_by_user(silent, ReplyKind.RECEIVED)

    found = insights(db, CONFIG, PROFILE)
    sites = [(s.name, s.found, s.suitable, s.applied, s.answered, s.good) for s in found.sites]
    assert sites == [("hirist", 1, 1, 1, 1, 1), ("linkedin", 3, 2, 2, 1, 0)]
    assert [(k.name, k.applied) for k in found.kinds] == [("data", 1), ("ai", 2), ("software", 0)]
    assert (found.total.found, found.total.applied, found.total.good) == (4, 3, 1)


def test_nothing_saved_yet(db: sqlite3.Connection) -> None:
    found = insights(db, CONFIG, PROFILE)
    assert (found.total.found, found.gaps, found.sites) == (0, [], [])


def test_unreadable_requirements_are_left_out(db: sqlite3.Connection) -> None:
    add(db, ["Go"], JobStatus.READY)
    db.execute("UPDATE jobs SET requirements_json = '{\"old\": 1}'")
    assert insights(db, CONFIG, PROFILE).jobs_read == 0


@pytest.mark.parametrize(
    ("title", "kind"),
    [
        ("Machine Learning Engineer", "ai"),
        ("AI/ML Intern", "ai"),
        ("Data Scientist", "data"),
        ("Power BI Developer", "data"),
        ("Full Stack Developer", "software"),
        ("SDE-1", "software"),
        ("Technical Writer", "other"),
        ("", "other"),
    ],
)
def test_kinds_of_jobs(title: str, kind: str) -> None:
    assert kind_of_job(title) == kind
