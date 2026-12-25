from pathlib import Path

import pytest

from job_copilot.core.filters import asks_for
from job_copilot.core.resume import Project, SkillGroup
from job_copilot.core.resume_versions import (
    VERSIONS,
    PointVersions,
    Versions,
    follow_changes,
    load_versions,
    save_versions,
)
from job_copilot.core.settings import Profile, load_settings, save_settings


def sample() -> Versions:
    return Versions(
        points=[PointVersions(point="Built maps.", ai="Drew maps.", data="Made maps.")],
        closings=["Likes data."],
        projects=[
            Project(name="Sales", technologies=["R"], bullets=["Drew charts.", "Cut costs."])
        ],
        skills=[SkillGroup(name="Tools", skills=["Excel", "R"])],
    )


@pytest.fixture
def data_dir(tmp_path: Path) -> Path:
    (tmp_path / VERSIONS).parent.mkdir()
    save_settings(tmp_path / "profile.json", Profile(skills=["Python", "excel"]))
    return tmp_path


def test_without_a_file_there_is_nothing_to_choose_from(tmp_path: Path) -> None:
    assert load_versions(tmp_path) == Versions()


def test_only_texts_that_the_user_called_true_are_used() -> None:
    versions = sample()
    assert versions.confirmed_only() == Versions(
        points=[PointVersions(point="Built maps.")],
        skills=[SkillGroup(name="Tools", skills=[])],
    )
    versions.confirmed = ["Made maps.", "Sales (R)", "Drew charts.", "R"]
    usable = versions.confirmed_only()
    assert usable.of("Built maps.") == {"data": "Made maps."}
    assert usable.of("Built a map.") == {}
    # One point of the project is still open, so none of it is used.
    assert usable.projects == []
    assert usable.skills[0].skills == ["R"]
    assert versions.unconfirmed == ["Drew maps.", "Likes data.", "Cut costs.", "Excel"]


def test_a_confirmation_ends_when_the_text_changes(data_dir: Path) -> None:
    save_versions(data_dir, sample(), confirm=True)
    versions = load_versions(data_dir)
    assert versions.unconfirmed == []
    assert versions.confirmed_only() == versions
    versions.points[0].ai = "Drew 90 maps."
    versions.projects[0].technologies.append("Spark")
    assert versions.unconfirmed == ["Drew 90 maps.", "Sales (R, Spark)"]
    assert versions.confirmed_only().projects == []


def test_confirmed_skills_also_count_when_jobs_are_checked(data_dir: Path) -> None:
    def skills() -> list[str]:
        return load_settings(data_dir / "profile.json", Profile).skills

    save_versions(data_dir, sample(), confirm=False)
    assert skills() == ["Python", "excel"]
    save_versions(data_dir, sample(), confirm=True)
    save_versions(data_dir, sample(), confirm=True)
    assert skills() == ["Python", "excel", "R"]


def test_versions_stay_with_a_rewritten_point_but_must_be_checked_again(data_dir: Path) -> None:
    save_versions(data_dir, sample(), confirm=True)
    before = ["Built maps.", "Cut costs."]
    # Sorting, or adding a point, changes nothing.
    follow_changes(data_dir, before, ["Cut costs.", "Built maps."])
    follow_changes(data_dir, before, ["Built 5 maps.", "Cut costs.", "Led."])
    assert load_versions(data_dir).unconfirmed == []

    follow_changes(data_dir, before, ["Built 5 maps.", "Cut costs."])
    versions = load_versions(data_dir)
    assert versions.of("Built 5 maps.") == {"ai": "Drew maps.", "data": "Made maps."}
    assert versions.unconfirmed == ["Drew maps.", "Made maps."]


@pytest.mark.parametrize(
    ("text", "skill", "named"),
    [
        ("Knows PostgreSQL.", "PostgreSQL", True),
        ("Knows Postgres.", "PostgreSQL", True),
        ("Data modelling and sklearn", "Data Modeling", True),
        ("Data modelling and sklearn", "Scikit-learn", True),
        ("React or Node developer", "React.js", True),
        ("Large Language Models", "LLMs (OpenAI, Mistral)", True),
        ("Build a REST API", "REST APIs", True),
        ("ML engineer", "Machine Learning", True),
        ("Knows MySQL.", "SQL", False),
        ("JavaScript", "Java", False),
        ("", "Java", False),
    ],
)
def test_a_skill_is_found_by_its_common_names(text: str, skill: str, named: bool) -> None:
    assert asks_for(text, skill) is named
