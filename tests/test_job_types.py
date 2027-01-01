"""Which kind of employment a job is, and looking for some kinds only."""

import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pytest

from job_copilot.automation.job_search import SEARCH_PAGES
from job_copilot.core.filters import Listing, Reason, check_listing, is_other_type
from job_copilot.core.job_types import JobType, as_text, job_types, types_named
from job_copilot.core.jobs import JobPosting, JobStore
from job_copilot.core.settings import Config, Profile, load_settings, save_settings

NOW = datetime(2026, 12, 31, 12, tzinfo=UTC)
FULL, INTERN, CONTRACT = JobType.FULL_TIME, JobType.INTERNSHIP, JobType.CONTRACT


def looking_for(*types: JobType) -> Config:
    return Config(job_titles=["Software Engineer"], job_types=list(types), job_types_chosen=True)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("FULL_TIME", [FULL]),
        ("FullTime", [FULL]),
        (["FULL_TIME", "INTERN"], [FULL, INTERN]),
        ("Regular Full Time (Entry Level)", [FULL]),
        ("Contractor", [CONTRACT]),
        ("Part time", [JobType.PART_TIME]),
        ("Internal tools", []),
        (None, []),
    ],
)
def test_the_words_of_the_sites_are_understood(text: object, expected: list[JobType]) -> None:
    assert types_named(text) == expected


@pytest.mark.parametrize(
    ("title", "stated", "text", "expected"),
    [
        ("Software Engineer Intern", "Full-time", "Build things.", [INTERN]),
        ("AI Engineer", None, "Job Type: Contract\nBuild things.", [CONTRACT]),
        ("AI Engineer", None, "Employment type\nFull-time, Part-time", [FULL, JobType.PART_TIME]),
        ("AI Engineer", None, "AI Engineer | Freelance | 100% remote", [JobType.FREELANCE]),
        ("AI Engineer", "Full-time", "This is a 6 month contract role.", [CONTRACT]),
        ("AI Engineer", None, "Internship duration: 6 months", [INTERN]),
        ("Contract Manager", None, "You review contracts.", [FULL]),
        ("AI Engineer", None, "You have done an internship before.", [FULL]),
        ("Smart Contract Developer", None, "Write Solidity.", [FULL]),
        ("AI Engineer", None, "Build things.", [FULL]),
        ("AI Engineer", "Internship", "", [INTERN]),
        ("AI Engineer", None, "", []),
    ],
)
def test_the_type_of_a_job(
    title: str, stated: str | None, text: str, expected: list[JobType]
) -> None:
    assert job_types(title, stated, text) == expected


@pytest.mark.parametrize(
    ("chosen", "title", "stated", "text", "reason"),
    [
        ([], "Software Engineer Intern", None, "", None),
        ([INTERN], "Software Engineer", "Full-time", "", Reason.JOB_TYPE_MISMATCH),
        ([INTERN], "Software Engineer", None, "", None),  # not known before it was read
        ([INTERN], "Software Engineer", None, "Build things.", Reason.JOB_TYPE_MISMATCH),
        ([INTERN], "Software Intern", None, "", None),  # they rarely say "Engineer"
        ([FULL], "Software Engineer Intern", None, "", Reason.JOB_TYPE_MISMATCH),
        ([FULL, CONTRACT], "Software Engineer", "Contract, Part-time", "", None),
    ],
)
def test_only_the_ticked_types_pass(
    chosen: list[JobType], title: str, stated: str | None, text: str, reason: Reason | None
) -> None:
    listing = Listing("Acme", title, job_type=stated)
    assert check_listing(listing, text, looking_for(*chosen), NOW).reason == reason


def test_the_type_is_kept_and_filled_in_later(db: sqlite3.Connection) -> None:
    store = JobStore(db)
    link = "https://boards.greenhouse.io/acme/jobs/7"
    posting = JobPosting(portal="greenhouse", url=link, title="Engineer", company="Acme")
    job_id = store.record(posting).job_id
    assert store.get(job_id)["job_type"] is None
    assert not is_other_type(store.get(job_id), looking_for(FULL))
    posting.job_type = as_text([INTERN])
    store.record(posting)
    assert store.get(job_id)["job_type"] == "Internship"
    assert is_other_type(store.get(job_id), looking_for(FULL))
    assert not is_other_type(store.get(job_id), looking_for(INTERN))
    assert not is_other_type(store.get(job_id), looking_for())


@pytest.mark.parametrize(
    ("portal", "chosen", "part"),
    [
        ("linkedin", [INTERN, CONTRACT], "f_JT=I%2CC"),
        ("indeed", [INTERN], "jt=internship"),
        ("naukri", [INTERN], "/ai-engineer-intern-jobs?k=ai%20engineer%20intern"),
        ("hirist", [INTERN], "/search/ai-engineer-intern?"),
        ("unstop", [INTERN], "https://unstop.com/internship?roles="),
        ("unstop", [FULL], "https://unstop.com/job?roles="),
    ],
)
def test_the_sites_are_asked_for_the_ticked_types(
    portal: str, chosen: list[JobType], part: str
) -> None:
    assert part in SEARCH_PAGES[portal].address("AI Engineer", looking_for(*chosen), Profile())


def test_indeed_is_not_asked_for_full_time_jobs() -> None:
    # It would leave out the ones that do not say so.
    assert "jt=" not in SEARCH_PAGES["indeed"].address("AI Engineer", looking_for(FULL), Profile())


def test_several_types_are_not_narrowed_to_one() -> None:
    config = looking_for(FULL, INTERN)
    assert "jt=" not in SEARCH_PAGES["indeed"].address("AI Engineer", config, Profile())
    assert "intern" not in SEARCH_PAGES["naukri"].address("AI Engineer", config, Profile())
    more = SEARCH_PAGES["unstop"].more
    assert more is not None
    internships = more("AI Engineer", config, Profile()) or ""
    assert internships.startswith("https://unstop.com/internship?")
    assert more("AI Engineer", looking_for(INTERN), Profile()) is None  # it is the first page then
    assert more("AI Engineer", looking_for(), Profile()) is None


def test_full_time_is_chosen_until_the_user_decides(tmp_path: Path) -> None:
    path = tmp_path / "config.json"
    assert load_settings(path, Config).job_types == [JobType.FULL_TIME]
    path.write_text('{"job_types": []}', encoding="utf-8")  # from before this was known
    assert load_settings(path, Config).job_types == [JobType.FULL_TIME]
    path.write_text('{"job_types": ["Contract"]}', encoding="utf-8")
    assert load_settings(path, Config).job_types == [JobType.CONTRACT]
    save_settings(path, Config(job_types=[], job_types_chosen=True))
    assert load_settings(path, Config).job_types == []
