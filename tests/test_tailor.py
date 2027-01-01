from typing import Any

import pytest
from pydantic import ValidationError

from job_copilot.ai.resume_tailor import (
    MAX_SKILLS_CHARACTERS,
    MAX_SUMMARY_CHARACTERS,
    Draft,
    apply_draft,
    resume_for_ai,
    shows_city,
    things_built,
)
from job_copilot.core.filters import Listing
from job_copilot.core.requirements import Requirements, Workplace
from job_copilot.core.resume import Project, Resume, SkillGroup
from job_copilot.core.resume_versions import PointVersions, Versions
from job_copilot.core.skills import Covered
from tests.resume_data import RESUME

NONE = Versions()


def draft(**changes: Any) -> Draft:
    empty: dict[str, Any] = {
        "kind": "other",
        "builds": [],
        "tools": [],
        "closing": 0,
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
    result = apply_draft(RESUME, NONE, draft(experience=wanted), "")
    before, after = RESUME.experience[0], result.experience[0]
    assert after == before.model_copy(update={"bullets": [third, first, second]})


REPORTS = "Built 5 reports."
WORDINGS = PointVersions(
    point=REPORTS,
    ai="Trained 5 models to write reports.",
    data="Analysed sales trends and customer churn in 5 reports.",
    software="Automated 5 reports in tested Python code.",
)


@pytest.mark.parametrize(
    ("kind", "jd", "shown"),
    [
        ("AI engineer", "", "ai"),
        ("machine learning engineer", "", "ai"),
        ("data analyst", "", "data"),
        ("data scientist", "", "data"),
        ("data engineer", "", "software"),
        ("software engineer", "", "software"),
        ("web developer", "Reports for customers", "software"),
        # Without a clear kind, the words of the job decide, whatever their endings.
        ("other", "", None),
        ("other", "Reports and the work that you do with them", None),
        ("other", "Analyzing trends", "data"),
        ("other", "Testing and automation", "software"),
        # They also decide when the job is clearly about something else.
        ("AI engineer", "Analysis of sales trends and churn with customers", "data"),
    ],
)
def test_points_are_worded_like_the_job(kind: str, jd: str, shown: Any) -> None:
    resume = with_text("Graduate.", REPORTS)
    result = apply_draft(resume, Versions(points=[WORDINGS]), draft(kind=kind), jd)
    wanted = REPORTS if shown is None else getattr(WORDINGS, shown)
    assert result.experience[0].bullets == [wanted]


@pytest.mark.parametrize("wanted", [[2, 1, 0], [1, 2, 0], [2]])
def test_a_point_that_refers_back_stays_behind_the_one_before_it(wanted: list[int]) -> None:
    maps, tests, costs = "Built 3 maps.", "Wrote tests for these maps.", "Cut costs."
    chosen = draft(experience=[{"entry": 0, "points": wanted}])
    result = apply_draft(with_text("Graduate.", maps, tests, costs), NONE, chosen, "")
    assert result.experience[0].bullets == [costs, maps, tests]


def project(name: str, *tools: str) -> Project:
    return Project(name=name, technologies=list(tools), bullets=[f"Built {name.lower()} pages."])


# Finder and Chatter are the user's own two. The numbers go on with 2 for these.
MORE = Versions(projects=[project("Sales", "Excel"), project("Stock"), project("Shop")])


@pytest.mark.parametrize(
    ("kind", "ranking", "shown"),
    [
        # Work with AI keeps the user's own two, in the better order.
        ("AI engineer", [2, 1, 0], ["Chatter", "Finder"]),
        ("AI engineer", [3, 2], ["Finder", "Chatter"]),
        # Only data analysis may replace both.
        ("data analyst", [3, 2, 0], ["Stock", "Sales"]),
        ("data analyst", [2, 1], ["Sales", "Chatter"]),
        # Everything else keeps at least one of them, the better one.
        ("software engineer", [4, 3, 1, 0], ["Shop", "Chatter"]),
        ("data scientist", [4, 0, 1], ["Shop", "Finder"]),
        ("other", [4], ["Shop", "Finder"]),
        # Wrong and repeated numbers are ignored.
        ("data analyst", [9, 3, 3, -1], ["Stock", "Finder"]),
    ],
)
def test_the_kind_of_job_decides_which_projects_may_be_replaced(
    kind: str, ranking: list[int], shown: list[str]
) -> None:
    chosen = draft(kind=kind, projects=[{"entry": n, "points": []} for n in ranking])
    result = apply_draft(RESUME, MORE, chosen, "")
    assert [project.name for project in result.projects] == shown


def test_the_point_that_introduces_a_project_stays_first() -> None:
    bullets = ["Built an app.", "Wrote 20 tests.", "Cut costs."]
    app = Project(name="App", technologies=[], bullets=bullets)
    resume = RESUME.model_copy(update={"projects": [app]})
    ranked = draft(projects=[{"entry": 0, "points": [2, 1, 0]}])
    result = apply_draft(resume, NONE, ranked, "")
    assert result.projects[0].bullets == ["Built an app.", "Cut costs.", "Wrote 20 tests."]


def test_skills_are_reordered_and_those_the_job_names_come_first() -> None:
    chosen = draft(skills=["Power BI", "Tableau", "SQL", "SQL"])
    result = apply_draft(RESUME, NONE, chosen, "")
    assert [(g.name, g.skills) for g in result.skills] == [
        ("Tools", ["Power BI", "Flask", "LangChain"]),
        ("Languages", ["SQL", "Python"]),
    ]
    result = apply_draft(RESUME, NONE, chosen, "Python and LangChain developer")
    assert [(g.name, g.skills) for g in result.skills] == [
        ("Languages", ["Python", "SQL"]),
        ("Tools", ["LangChain", "Power BI", "Flask"]),
    ]


def test_an_extra_skill_is_shown_only_if_the_job_names_it() -> None:
    versions = Versions(
        skills=[
            SkillGroup(name="Languages", skills=["R", "python", "Go"]),
            SkillGroup(name="Cloud", skills=["AWS"]),
        ]
    )
    chosen = draft(skills=["Go", "AWS", "SQL"])
    for jd, shown in (
        ("Kubernetes, Rust", [("Languages", ["SQL", "Python"])]),
        ("We use R.", [("Languages", ["R", "SQL", "Python"])]),
        ("AWS", [("Cloud", ["AWS"]), ("Languages", ["SQL", "Python"])]),
    ):
        result = apply_draft(RESUME, versions, chosen, jd)
        assert [(g.name, g.skills) for g in result.skills if g.name != "Tools"] == shown


def test_extra_skills_push_out_the_least_useful_ones_to_stay_on_one_line() -> None:
    own = [f"Skill number {n}" for n in range(7)]
    resume = RESUME.model_copy(update={"skills": [SkillGroup(name="Tools", skills=own)]})
    versions = Versions(skills=[SkillGroup(name="Tools", skills=["Spark", "Kafka"])])
    chosen = draft(skills=[own[5]])
    result = apply_draft(resume, versions, chosen, "Spark and Kafka, or skill number 6")
    shown = result.skills[0].skills
    assert shown[:4] == [own[6], "Spark", "Kafka", own[5]]
    assert len(f"Tools: {', '.join(shown)}") <= MAX_SKILLS_CHARACTERS
    assert own[4] not in shown
    # Without extra skills nothing is lost, however long the line is.
    assert len(apply_draft(resume, versions, chosen, "").skills[0].skills) == 7


DATA = [
    "Excel (VLOOKUP, XLOOKUP, Pivot Charts)",
    "Databases (MySQL, SQLite, Joins)",
    "AI Agents (Tool Calling)",
    "Python",
]


def test_a_skill_that_one_of_the_users_covers_is_named_with_it() -> None:
    groups = [
        SkillGroup(name="Data", skills=["Python", "Excel", "Databases (MySQL, SQLite)"]),
        SkillGroup(name="Other", skills=["Git"]),
    ]
    resume = RESUME.model_copy(update={"skills": groups})
    versions = Versions(skills=[SkillGroup(name="Data", skills=["AI Agents", "Spark"])])
    inside = {
        "Excel": ["VLOOKUP", "XLOOKUP", "Pivot Charts", "Macros"],
        "MySQL": ["Joins"],
        "AI Agents": ["Tool Calling"],
        "Rust": ["Cargo"],
    }
    jd = "VLOOKUP, XLOOKUP, pivot charts, joins and tool calling"
    covered = Covered(inside)
    result = apply_draft(resume, versions, draft(skills=["Excel"]), jd, covered)
    assert [(g.name, g.skills) for g in result.skills] == [
        ("Data", DATA),
        ("Other", ["Git"]),
    ]
    assert len(f"Data: {', '.join(result.skills[0].skills)}") <= MAX_SKILLS_CHARACTERS
    # A line that is too long loses them again, but never the user's own skill.
    alone = resume.model_copy(update={"skills": [SkillGroup(name="Data", skills=["Excel"])]})
    long = Covered({"Excel": ["x" * 60, "y" * 60]})
    shown = apply_draft(alone, NONE, draft(), "", long).skills[0].skills
    assert shown == [f"Excel ({'x' * 60})"]


def test_a_general_name_stands_beside_the_skill_and_not_inside_it() -> None:
    groups = [SkillGroup(name="Web", skills=["Git", "HTML", "CSS"])]
    resume = RESUME.model_copy(update={"skills": groups})
    covered = Covered({"HTML": ["Hyper Text Markup Language"]}, {"HTML": ["Web Development"]})
    [group] = apply_draft(resume, NONE, draft(), "HTML and CSS", covered).skills
    assert group.skills == ["HTML (Hyper Text Markup Language)", "Web Development", "CSS", "Git"]


def test_the_ai_cannot_write_into_the_resume() -> None:
    for text in ({"summary": "Expert."}, {"experience": [{"entry": 0, "points": ["Led a team."]}]}):
        with pytest.raises(ValidationError):
            draft(**text)
    chosen = draft(builds=[0], tools=["Tableau", "Python"], skills=["Tableau"])
    assert "Tableau" not in apply_draft(RESUME, NONE, chosen, "Tableau").model_dump_json()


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
        # The first sentence always stays.
        ("Builds maps.", "Builds maps. {}"),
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
    new = "Builds reports and dashboards using Python and LLMs, with working knowledge of Excel"
    summary = apply_draft(resume, NONE, chosen, "").summary
    assert summary == tailored.format(f"{new} and Flask.")


@pytest.mark.parametrize(
    ("closing", "end"), [(0, "Likes data. Runs."), (1, "Swims."), (2, "Sings.")]
)
def test_the_summary_ends_with_the_chosen_sentence(closing: int, end: str) -> None:
    resume = with_text("Graduate. Builds maps using R. Likes data. Runs.", "Built 5 maps.")
    versions = Versions(closings=["Swims.", "Sings."])
    # Also when nothing in the sentence before it suits the job.
    chosen = draft(closing=closing)
    assert (
        apply_draft(resume, versions, chosen, "").summary == f"Graduate. Builds maps using R. {end}"
    )
    chosen = draft(closing=closing, builds=[0], tools=["Python"])
    new = f"Graduate. Builds maps, with working knowledge of Python. {end}"
    assert apply_draft(resume, versions, chosen, "").summary == new


@pytest.mark.parametrize("closing", [-1, 3])
def test_a_wrong_number_keeps_the_end_of_the_summary(closing: int) -> None:
    resume = with_text("Graduate. Likes data.")
    versions = Versions(closings=["Swims.", "Sings."])
    assert apply_draft(resume, versions, draft(closing=closing), "").summary == resume.summary


def test_the_summary_can_name_work_from_the_other_projects() -> None:
    chosen = draft(builds=[1], tools=["Excel", "Python"])
    resume = with_text("Graduate. Likes data.", "Built 5 maps.")
    assert things_built(resume) == ["maps"]
    result = apply_draft(resume, MORE, chosen, "")
    new = "Builds sales pages using Excel, with working knowledge of Python."
    assert result.summary == f"Graduate. {new} Likes data."


@pytest.mark.parametrize(
    ("builds", "tools"),
    [([], ["Python"]), ([1], ["Python"]), ([0], []), ([0], ["Tableau"])],
)
def test_the_summary_stays_when_nothing_fits(builds: list[int], tools: list[str]) -> None:
    result = apply_draft(RESUME, NONE, draft(builds=builds, tools=tools), "")
    assert result.summary == RESUME.summary


def test_the_new_sentence_is_not_too_long() -> None:
    made = ["Built Power BI maps.", "Built bots in Python.", "Built forms.", "Built charts."]
    chosen = draft(builds=[0, 1, 2, 3], tools=["Power BI", "Python", "Excel", "LLMs"])

    def added(start: str) -> str:
        tailored = apply_draft(with_text(start, *made), NONE, chosen, "")
        return tailored.summary.removeprefix(start).strip()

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
