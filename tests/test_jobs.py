import sqlite3
from datetime import UTC, date, datetime
from typing import Any

import pytest

from job_copilot.core.jobs import JobPosting, JobStatus, JobStore


def posting(**changes: Any) -> JobPosting:
    values: dict[str, Any] = {
        "portal": "linkedin",
        "url": "https://www.linkedin.com/jobs/view/1",
        "company": "Acme Technologies Pvt. Ltd.",
        "title": "Software Engineer",
        "location": "Bengaluru, Karnataka, India",
    }
    return JobPosting(**(values | changes))


def elsewhere(**changes: Any) -> JobPosting:
    """The same job, seen on Naukri."""
    values = {"portal": "naukri", "url": "https://www.naukri.com/job-9", "external_id": "9"}
    return posting(**(values | changes))


def test_same_url_or_id_is_one_job(db: sqlite3.Connection) -> None:
    store = JobStore(db)
    first = store.record(posting())
    again = store.record(posting(url="https://in.linkedin.com/jobs/view/se-at-acme-1?trk=a"))
    assert first.is_new
    assert not again.is_new
    assert again.job_id == first.job_id


def test_same_job_on_another_portal_is_a_duplicate(db: sqlite3.Connection) -> None:
    store = JobStore(db)
    first = store.record(posting())
    other = store.record(elsewhere(company="ACME Technologies", location="Bangalore"))
    assert (other.job_id, other.is_new) == (first.job_id, False)
    portals = [r["portal"] for r in db.execute("SELECT portal FROM job_sources ORDER BY id")]
    assert portals == ["linkedin", "naukri"]


@pytest.mark.parametrize(
    "changes",
    [
        {"company": "Other"},
        {"title": "Software Engineer II"},
        {"location": "Pune"},
        {"location": ""},
    ],
)
def test_any_different_or_missing_field_is_a_new_job(
    db: sqlite3.Connection, changes: dict[str, str]
) -> None:
    store = JobStore(db)
    store.record(posting())
    assert store.record(elsewhere(**changes)).is_new


def test_blank_details_never_match_each_other(db: sqlite3.Connection) -> None:
    store = JobStore(db)
    blank = {"company": "", "title": "", "location": ""}
    store.record(posting(**blank))
    assert store.record(elsewhere(**blank)).is_new


def found_without_company(**changes: Any) -> JobPosting:
    values = {"portal": "hirist", "url": "https://www.hirist.com/j/acme-x-5", "external_id": None}
    return posting(**(values | {"title": "Acme - Software Engineer", "company": ""} | changes))


def test_a_duplicate_is_noticed_once_the_company_is_known(db: sqlite3.Connection) -> None:
    store = JobStore(db)
    first = store.record(posting())
    store.set_status(first.job_id, JobStatus.APPLIED)
    found = store.record(found_without_company())
    assert found.is_new

    known = found_without_company(title=posting().title, company=posting().company)
    assert store.record(known).job_id == first.job_id
    assert store.count_by_status() == {"APPLIED": 1}
    assert store.find(known.url) == first.job_id
    # Reading it again changes nothing.
    assert store.record(known).job_id == first.job_id


def test_the_page_corrects_a_title_that_was_found_with_the_company_in_it(
    db: sqlite3.Connection,
) -> None:
    store = JobStore(db)
    job_id = store.record(found_without_company()).job_id
    store.record(found_without_company(title="Software Engineer", company="Acme"))
    assert (store.get(job_id)["title"], store.get(job_id)["company"]) == (
        "Software Engineer",
        "Acme",
    )


def test_a_job_the_user_works_on_is_never_merged(db: sqlite3.Connection) -> None:
    store = JobStore(db)
    store.record(posting())
    started = store.record(found_without_company()).job_id
    store.set_status(started, JobStatus.AWAITING_REVIEW)
    known = found_without_company(title=posting().title, company=posting().company)
    assert store.record(known).job_id == started


def test_symbols_in_titles_matter(db: sqlite3.Connection) -> None:
    store = JobStore(db)
    store.record(posting(title="C++ Developer"))
    assert store.record(elsewhere(title="C# Developer")).is_new


@pytest.mark.parametrize(
    ("first", "second", "is_new"),
    [
        (
            {"posted_at": datetime(2026, 12, 1, tzinfo=UTC)},
            {"posted_at": datetime(2026, 12, 6, tzinfo=UTC)},
            False,
        ),
        (
            {"posted_at": datetime(2026, 9, 1, tzinfo=UTC)},
            {"posted_at": datetime(2026, 12, 1, tzinfo=UTC)},
            True,
        ),
        ({"posted_at": datetime(2026, 9, 1, tzinfo=UTC)}, {}, False),
        ({"deadline_at": date(2026, 9, 1)}, {"deadline_at": date(2026, 12, 1)}, True),
    ],
)
def test_dates_only_separate_reposts(
    db: sqlite3.Connection, first: dict[str, date], second: dict[str, date], is_new: bool
) -> None:
    store = JobStore(db)
    store.record(posting(**first))
    assert store.record(elsewhere(**second)).is_new is is_new


def test_ats_ids_are_scoped_to_the_employer(db: sqlite3.Connection) -> None:
    store = JobStore(db)
    for company in ("one", "two"):
        result = store.record(
            posting(
                portal="workday",
                url=f"https://{company}.wd3.myworkdayjobs.com/job/JR1",
                external_id="JR1",
                company=company,
            )
        )
        assert result.is_new


def test_seeing_a_job_again_fills_blanks_only(db: sqlite3.Connection) -> None:
    store = JobStore(db)
    job_id = store.record(posting(company="", title="Kept")).job_id
    store.record(posting(company="Acme", title="Ignored"))
    job = store.get(job_id)
    assert (job["company"], job["company_norm"], job["title"]) == ("Acme", "acme", "Kept")


def test_which_jobs_are_processed(db: sqlite3.Connection) -> None:
    store = JobStore(db)
    job_id = store.record(posting()).job_id
    assert store.should_process(job_id, "v1")

    store.set_status(
        job_id, JobStatus.SKIPPED_FILTER, reason_code="TITLE_MISMATCH", filter_hash="v1"
    )
    assert not store.should_process(job_id, "v1")
    assert store.should_process(job_id, "v2")

    for status in (JobStatus.FAILED, JobStatus.SKIPPED_BY_USER, JobStatus.APPLIED):
        store.set_status(job_id, status)
        assert not store.should_process(job_id, "v3")


def test_applied_is_final_and_history_is_kept(db: sqlite3.Connection) -> None:
    store = JobStore(db)
    job_id = store.record(posting()).job_id
    store.set_status(job_id, JobStatus.APPLIED)
    with pytest.raises(ValueError, match="already applied"):
        store.set_status(job_id, JobStatus.READY)
    events = [r["status"] for r in db.execute("SELECT status FROM job_events ORDER BY id")]
    assert events == ["DISCOVERED", "APPLIED"]
    assert store.count_by_status() == {"APPLIED": 1}


def test_a_job_closes_only_with_its_last_listing(db: sqlite3.Connection) -> None:
    store = JobStore(db)
    start = "https://jobs.lever.co/acme/"
    links = [f"{start}0c1d2e3f-1111-2222-3333-44445555666{n}" for n in range(2)]
    job_id = store.record(posting(portal="lever", url=links[0], external_id="a")).job_id
    assert store.record(posting(portal="lever", url=links[1], external_id="b")).job_id == job_id

    assert store.close_missing("lever", start, links[:1]) == 0
    assert store.get(job_id)["status"] == "DISCOVERED"
    assert store.close_missing("lever", start, []) == 1
    assert store.get(job_id)["status"] == "FAILED"
    assert store.close_missing("lever", start, []) == 0
    assert store.close_missing("lever", start, links[1:]) == 0  # listed again
    assert store.get(job_id)["status"] == "DISCOVERED"

    store.set_status(job_id, JobStatus.FAILED, detail="The page could not be read.")
    store.close_missing("lever", start, links)
    assert store.get(job_id)["status"] == "FAILED"


def test_unknown_job(db: sqlite3.Connection) -> None:
    with pytest.raises(KeyError):
        JobStore(db).set_status(999, JobStatus.READY)
