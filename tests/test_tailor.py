from typing import Any

import pytest
from pydantic import ValidationError

from job_copilot.ai.resume_tailor import (
    MAX_SUMMARY_CHARACTERS,
    Draft,
    apply_draft,
    resume_for_ai,
    shows_city,
    things_built,
)
from job_copilot.core.filters import Listing
from job_copilot.core.requirements import Requirements, Workplace
from job_copilot.core.resume import Resume, SkillGroup
from tests.resume_data import RESUME


def draft(**changes: Any) -> Draft:
    empty: dict[str, Any] = {
        "builds": [],
        "tools": [],
        "experience": [],
        "projects": [],
        "skills": [],
    }
    return Draft.model_validate(empty | changes)


def with_text(summary: str, *points: str) -> Resume:
    """The sample resume with other points in its job, and two skills that it never used."""
    job = RESUME.experience[0].model_copy(update={"bullets": list(points)})
    skills = [*RESUME.skills, SkillGroup(name="More", skills=["Excel", "LLMs (OpenAI, Mistral)"])]
    return RESUME.model_copy(update={"summary": summary, "experience": [job], "skills": skills})


def test_points_are_sorted_but_never_changed_lost_or_repeated() -> None:
    first, second, third = RESUME.experience[0].bullets
    wanted = [{"entry": 0, "points": [2, 9, 2, -1, 0]}, {"entry": 5, "points": [0]}]
    result = apply_draft(RESUME, draft(experience=wanted))
    before, after = RESUME.experience[0], result.experience[0]
    assert after == before.model_copy(update={"bullets": [third, first, second]})


@pytest.mark.parametrize("wanted", [[2, 1, 0], [1, 2, 0], [2]])
def test_a_point_that_refers_back_stays_behind_the_one_before_it(wanted: list[int]) -> None:
    maps, tests, costs = "Built 3 maps.", "Wrote tests for these maps.", "Cut costs."
    chosen = draft(experience=[{"entry": 0, "points": wanted}])
    result = apply_draft(with_text("Graduate.", maps, tests, costs), chosen)
    assert result.experience[0].bullets == [costs, maps, tests]


def test_projects_are_ranked_and_limited() -> None:
    ranked = draft(projects=[{"entry": n, "points": [1]} for n in (1, 7, 1, 0)])
    result = apply_draft(RESUME, ranked)
    assert [project.name for project in result.projects] == ["Chatter", "Finder"]
    assert result.projects[1].bullets == ["Wrote 20 tests.", "Built a search tool with Flask."]
    only_one = apply_draft(RESUME, ranked, max_projects=1)
    assert [project.name for project in only_one.projects] == ["Chatter"]


def test_skills_are_reordered_but_never_added_or_lost() -> None:
    result = apply_draft(RESUME, draft(skills=["Power BI", "Tableau", "SQL", "SQL"]))
    assert [(g.name, g.skills) for g in result.skills] == [
        ("Tools", ["Power BI", "Flask", "LangChain"]),
        ("Languages", ["SQL", "Python"]),
    ]


def test_the_ai_cannot_write_into_the_resume() -> None:
    for text in ({"summary": "Expert."}, {"experience": [{"entry": 0, "points": ["Led a team."]}]}):
        with pytest.raises(ValidationError):
            draft(**text)
    chosen = draft(builds=[0], tools=["Tableau", "Python"], skills=["Tableau"])
    assert "Tableau" not in apply_draft(RESUME, chosen).model_dump_json()


@pytest.mark.parametrize(
    ("point", "things"),
    [
        ("Built 5+ Power BI dashboards on key trends.", ["Power BI dashboards"]),
        (
            "Prepared clean datasets through SQL steps, built 5 maps for sales, and automated "
            "weekly reports, which saved time.",
            ["clean datasets", "maps", "weekly reports"],
        ),
        ("Designed and tested Node.js services for 3 teams.", ["Node.js services"]),
        # The user only used, improved or met the other things in these points.
        (
            "Developed 3 AI features in Python, connecting language models to forms.",
            ["AI features"],
        ),
        ("Developed AI features, connecting language models to forms.", ["AI features"]),
        ("Contributed 30+ changes, using coding assistants and testing edge cases.", []),
        ("Helped with building reports.", []),
        ("Tested newly created forms.", []),
        ("Used forms built by other teams.", []),
        ("Built an app that reads contracts and creates reports.", []),
        ("Built dashboards and led teams.", ["dashboards"]),
        # These do not fit after "Builds".
        ("Built a set of dashboards, created the forms, designed over 20 maps.", []),
    ],
)
def test_only_what_the_user_made_counts_as_built(point: str, things: list[str]) -> None:
    assert things_built(with_text("Graduate.", point)) == things


def test_the_list_in_the_summary_counts_as_built() -> None:
    summary = "Graduate. Builds web apps, clean reports, and tools using Python. Tests all forms."
    resume = with_text(summary, "Built clean reports.", "Built 5 maps.")
    assert things_built(resume) == ["web apps", "clean reports", "tools", "maps"]


@pytest.mark.parametrize(
    ("summary", "tailored"),
    [
        ("Graduate. Builds maps using R. Likes data.", "Graduate. {} Likes data."),
        ("Graduate. Likes data. Builds maps.", "Graduate. Likes data. {}"),
        ("Graduate. Likes data.", "Graduate. {} Likes data."),
        ("Graduate.", "Graduate. {}"),
        ("Builds maps.", "{}"),
    ],
)
def test_one_sentence_of_the_summary_is_put_together_from_the_resume(
    summary: str, tailored: str
) -> None:
    resume = with_text(summary, "Built 5 dashboards using Python.", "Created reports with an LLM.")
    things = things_built(resume)
    chosen = draft(
        builds=[
            things.index("reports"),
            things.index("dashboards"),
            things.index("reports"),
            7,
            -1,
        ],
        # Flask was used in a project, but not for these things. Docker is not in the resume.
        tools=["python", "Excel", "Docker", "Flask", "LLMs (OpenAI, Mistral)", "LLMs"],
    )
    new = "Builds reports and dashboards using Python and LLMs, with working knowledge of Excel."
    assert apply_draft(resume, chosen).summary == tailored.format(new)


@pytest.mark.parametrize(
    ("builds", "tools"),
    [([], ["Python"]), ([1], ["Python"]), ([0], []), ([0], ["Tableau"]), ([0], ["Flask"])],
)
def test_the_summary_stays_when_nothing_fits(builds: list[int], tools: list[str]) -> None:
    result = apply_draft(RESUME, draft(builds=builds, tools=tools))
    assert result.summary == RESUME.summary


def test_the_new_sentence_is_not_too_long() -> None:
    made = ["Built Power BI maps.", "Built bots in Python.", "Built forms.", "Built charts."]
    chosen = draft(builds=[0, 1, 2, 3], tools=["Power BI", "Python", "Excel", "LLMs"])

    def added(start: str) -> str:
        return apply_draft(with_text(start, *made), chosen).summary.removeprefix(start).strip()

    # Three things at most, and not "Power BI maps using Power BI".
    things = "Builds Power BI maps, bots, and forms using Python"
    assert added("Graduate.") == f"{things}, with working knowledge of Excel and LLMs."
    # The longest list gets shorter first.
    shorter = "Builds Power BI maps and bots using Python, with working knowledge of Excel."
    space = MAX_SUMMARY_CHARACTERS - len(f" {shorter}")
    assert added("G" * (space - 1) + ".") == shorter
    assert added("G" * (MAX_SUMMARY_CHARACTERS - 1) + ".") == ""
    assert added("") == ""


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
