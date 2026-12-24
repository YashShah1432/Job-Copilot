from typing import Any

import pytest

from job_copilot.ai.resume_tailor import Draft, apply_draft, resume_for_ai, shows_city
from job_copilot.core.filters import Listing
from job_copilot.core.requirements import AnyOfSkills, Requirements, Workplace
from tests.resume_data import RESUME

NEEDS = Requirements(required_skills=[AnyOfSkills(any_of=["Tableau"]), AnyOfSkills(any_of=["SQL"])])
FIRST = RESUME.experience[0].bullets[0]


def draft(**changes: Any) -> Draft:
    empty: dict[str, Any] = {"summary": "", "experience": [], "projects": [], "skills": []}
    return Draft.model_validate(empty | changes)


def rewrite(text: str, entry: int = 0, source: int = 0) -> Draft:
    return draft(experience=[{"entry": entry, "bullets": [{"source": source, "text": text}]}])


def test_a_truthful_rewrite_is_used_and_moved_first() -> None:
    new = "Built 5 reporting dashboards in Power BI."
    result = apply_draft(RESUME, rewrite(new, source=1), NEEDS)
    assert result.experience[0].bullets == [new, FIRST, RESUME.experience[0].bullets[2]]


@pytest.mark.parametrize(
    "text",
    [
        "Cleaned 50,000+ records using Python.",
        "Cleaned 10,000+ records using Python and Tableau.",
        "Cleaned 10,000+ records using Python and tableau.",
        "Cleaned 10,000+ records using Python and LangChain.",
        "Cleaned 10,000+ records using Python for Google.",
        "Led a team that cleaned 10,000+ records using Python.",
        "",
        "Cleaned 10,000+ records.",
        "Cleaned many records using Python.",
        "Cleaned 10,000+ records using Python " + "very carefully " * 20,
    ],
)
def test_invented_content_falls_back_to_the_original(text: str) -> None:
    assert apply_draft(RESUME, rewrite(text), NEEDS).experience[0].bullets[0] == FIRST


@pytest.mark.parametrize("changed", ["Built 5+ dashboards", "Built 5% more dashboards"])
def test_a_number_keeps_its_exact_form(changed: str) -> None:
    result = apply_draft(RESUME, rewrite(f"{changed} in Power BI.", source=1), NEEDS)
    assert result.experience[0].bullets[0] == "Built 5 dashboards in Power BI."


def test_a_rewrite_cannot_overstate_what_the_user_did() -> None:
    original = "Contributed to risk checks that flag unfair clauses."
    resume = RESUME.model_copy(deep=True)
    resume.experience[0].bullets = [original]
    for text in (
        "Implemented risk checks that flag unfair clauses in leases.",
        "Built risk checks that flag unfair clauses.",
    ):
        assert apply_draft(resume, rewrite(text), NEEDS).experience[0].bullets == [original]
    fair = "Contributed to risk checks that flag clauses unfair to customers."
    assert apply_draft(resume, rewrite(fair), NEEDS).experience[0].bullets == [fair]


def test_wrong_references_are_ignored() -> None:
    for bad in (rewrite(FIRST, entry=9), rewrite("Unrelated text."), rewrite(FIRST, entry=-1)):
        assert apply_draft(RESUME, bad, NEEDS).experience == RESUME.experience


def test_mixed_up_numbers_never_repeat_or_lose_a_point() -> None:
    first, second, third = RESUME.experience[0].bullets
    swapped = [{"source": 2, "text": second}, {"source": 1, "text": third}]
    result = apply_draft(RESUME, draft(experience=[{"entry": 0, "bullets": swapped}]), NEEDS)
    assert result.experience[0].bullets == [second, third, first]


def test_special_hyphens_become_ordinary_ones() -> None:
    result = apply_draft(
        RESUME, rewrite("Cleaned 10,000+ well\u2011kept records in Python."), NEEDS
    )
    assert result.experience[0].bullets[0] == "Cleaned 10,000+ well-kept records in Python."


def test_summary_may_use_anything_in_the_resume_but_nothing_else() -> None:
    good = "Graduate with internship experience in SQL, Python and Power BI."
    assert apply_draft(RESUME, draft(summary=good), NEEDS).summary == good
    at_least = "Graduate who cleaned 10,000 records with Python and SQL."
    assert apply_draft(RESUME, draft(summary=at_least), NEEDS).summary == at_least
    too_long = "Graduate skilled in Python and SQL. " * 12
    more = "Graduate who built 5+ dashboards in Power BI."
    for bad in ("Graduate skilled in Tableau.", "Graduate with 7 years of Python.", more, too_long):
        assert apply_draft(RESUME, draft(summary=bad), NEEDS).summary == RESUME.summary


def test_summary_cannot_claim_the_title_of_the_job() -> None:
    claim = draft(summary="Data analyst skilled in Python and SQL.")
    assert apply_draft(RESUME, claim, NEEDS, "Data Analyst").summary == RESUME.summary
    held = draft(summary="Data intern skilled in Python and SQL.")
    assert apply_draft(RESUME, held, NEEDS, "Data Intern").summary == held.summary


def test_skills_are_reordered_but_never_added_or_lost() -> None:
    result = apply_draft(RESUME, draft(skills=["Power BI", "Tableau", "SQL", "SQL"]), NEEDS)
    assert [(g.name, g.skills) for g in result.skills] == [
        ("Tools", ["Power BI", "Flask", "LangChain"]),
        ("Languages", ["SQL", "Python"]),
    ]


def test_projects_are_ranked_and_limited() -> None:
    ranked = draft(projects=[{"entry": 1, "bullets": []}])
    assert [p.name for p in apply_draft(RESUME, ranked, NEEDS).projects] == ["Chatter", "Finder"]
    only_one = apply_draft(RESUME, ranked, NEEDS, max_projects=1)
    assert [p.name for p in only_one.projects] == ["Chatter"]


def test_facts_never_change() -> None:
    result = apply_draft(RESUME, rewrite("Built 5 dashboards.", source=1), NEEDS)
    assert result.contact == RESUME.contact
    assert result.education == RESUME.education
    before, after = RESUME.experience[0], result.experience[0]
    assert (after.company, after.role, after.dates) == (before.company, before.role, before.dates)


def test_contact_details_are_not_sent_to_the_ai() -> None:
    text = resume_for_ai(RESUME)
    for private in ("Asha", "5550100", "asha@example.com"):
        assert private not in text


@pytest.mark.parametrize(
    ("mode", "places", "shown"),
    [
        (None, ["Pune, India"], True),
        (None, ["Mumbai", "Pune"], True),
        (None, ["Bangalore"], False),
        ("Remote", ["Bangalore"], True),
        (None, [], True),
    ],
)
def test_city_is_shown_only_for_local_or_remote_jobs(
    mode: Any, places: list[str], shown: bool
) -> None:
    needs = Requirements(workplace=Workplace(work_mode=mode, locations=places))
    assert shows_city("Pune", needs, Listing()) is shown


def test_city_uses_the_listing_when_the_jd_is_silent() -> None:
    assert not shows_city("Pune", Requirements(), Listing(location="Chennai"))


def test_percent_signs_stay_attached() -> None:
    result = apply_draft(
        RESUME, rewrite("Cut manual effort by 30\u202f% overall.", source=2), NEEDS
    )
    assert result.experience[0].bullets[0] == "Cut manual effort by 30% overall."
