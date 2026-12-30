"""How well a job fits the user, from 0 to 100. Worked out by code, so it costs nothing.

It decides the order of jobs, and `verifier.py` leaves out those below the user's limit. Their age
does not count, so that a job never drops below the limit only by waiting.
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any, Protocol

from pydantic import ValidationError

from job_copilot.core.filters import (
    missing_skills,
    place_words,
    skill_names,
    title_words,
    work_mode,
)
from job_copilot.core.jobs import normalise_location
from job_copilot.core.requirements import Requirements
from job_copilot.core.settings import Config, Profile
from job_copilot.core.text import contains_phrase, normalise

# What each part can add. Together 100.
_SKILLS, _TITLE, _EXPERIENCE, _PLACE = 60, 20, 10, 10
_UNKNOWN = 0.6  # for what a job does not say
_SHORT_TEXT = 300  # characters; shorter ones only repeat the title, the place and the pay
# What some adverts have in place of a description: empty headings, and what the card shows anyway.
_HEADING = re.compile(
    r"(?:roles?(?: (?:&|and) responsibilit(?:y|ies))?|(?:key )?responsibilit(?:y|ies)"
    r"|preferred candidate profile|perks (?:&|and) benefits|benefits|(?:job )?(?:description"
    r"|overview|summary|details)|about (?:the |this )?(?:job|role|company|us|position)"
    r"|requirements?|qualifications?|(?:key |required )?skills?)\W*",
    re.I,
)
_FACT = re.compile(
    r"(?:company|location|city|(?:employment|job|work) (?:type|mode|title|location)|type|role|title"
    r"|compensation|salary|ctc|pay|stipend|experience|openings?|vacancies|duration|industry)\b"
    r"[^:\n]{0,20}:.{0,120}",
    re.I,
)
_MANY_SKILLS = 6  # a description that names this many of the user's skills is about their work


@dataclass(frozen=True)
class Match:
    percent: int
    # Whether the description was not checked yet, so that this may still change a lot.
    is_estimate: bool
    reasons: list[str]

    def __str__(self) -> str:
        return f"about {self.percent}%" if self.is_estimate else f"{self.percent}%"


class JobRow(Protocol):
    """A row of the table `jobs`."""

    def __getitem__(self, column: str, /) -> Any: ...


def match(job: JobRow, config: Config, profile: Profile) -> Match:
    needs = _requirements(job["requirements_json"])
    skills, about_skills = _skills(needs, job["jd_text"] or "", profile)
    if says_little(job):
        skills, about_skills = 0, "The description is almost empty. Look at who is behind it."
    title, about_title = _title(job["title"], config)
    place, about_place = _place(job, needs, profile)
    points = (
        _SKILLS * skills
        + _TITLE * title
        + _EXPERIENCE * _experience(needs, profile)
        + _PLACE * place
    )
    reasons = [reason for reason in (about_skills, about_title, about_place) if reason]
    return Match(round(points), needs is None, reasons)


def says_little(job: JobRow) -> bool:
    """Whether the description is almost empty, as in some adverts that only collect resumes."""
    needs = _requirements(job["requirements_json"])
    text = (job["jd_text"] or "").strip()
    return needs is not None and not needs.required_skills and len(text) < _SHORT_TEXT


def has_no_description(title: str, jd_text: str) -> bool:
    """Whether the text only has headings, the title and facts such as the place and the pay."""
    lines = [line.strip() for line in jd_text.splitlines() if normalise(line)]
    return all(
        _HEADING.fullmatch(line) or _FACT.fullmatch(line) or normalise(line) == normalise(title)
        for line in lines
    )


def states_nothing(needs: Requirements) -> bool:
    """Whether a job names no skills, no experience, no education and no notice period."""
    parts = (needs.experience, needs.education, needs.notice)
    return not needs.required_skills and all(part == type(part)() for part in parts)


def needs_in_short(job: JobRow, profile: Profile) -> str:
    """What a checked job asks for, such as "0-2 years, 7 of 9 skills"."""
    needs = _requirements(job["requirements_json"])
    if needs is None:
        return ""
    low, high = needs.experience.min_years, needs.experience.max_years
    if low is None and high is None:
        years = "years not stated"
    elif high is None:
        years = f"{low:g}+ years" if low else "no experience needed"
    else:
        years = f"{high:g} years" if low == high else f"{low or 0:g}-{high:g} years"
    total = len(needs.required_skills)
    held = total - len(missing_skills(needs.required_skills, profile))
    return f"{years}, {f'{held} of {total} skills' if total else 'skills not stated'}"


def best_first[Row: JobRow](
    jobs: Iterable[Row], config: Config, profile: Profile
) -> list[tuple[Row, Match]]:
    """The best matches first. Equal ones keep their order."""
    rated = [(job, match(job, config, profile)) for job in jobs]
    return sorted(rated, key=lambda pair: -pair[1].percent)


def _requirements(saved: str | None) -> Requirements | None:
    try:
        return Requirements.model_validate_json(saved) if saved else None
    except ValidationError:  # saved by an older version
        return None


def _skills(needs: Requirements | None, jd_text: str, profile: Profile) -> tuple[float, str]:
    if needs is None:
        if not jd_text:
            return _UNKNOWN, "The description has not been checked yet."
        text = normalise(jd_text)
        named = sum(
            any(contains_phrase(text, name) for name in skill_names(skill))
            for skill in profile.skills
        )
        return min(1, named / _MANY_SKILLS), f"The description names {named} of your skills."
    total = len(needs.required_skills)
    if not total:
        return _UNKNOWN, "The description does not say which skills are required."
    missing = missing_skills(needs.required_skills, profile)
    if not missing:
        return 1, f"You have all {total} required skills." if total > 1 else "You have the skill."
    held = total - len(missing)
    return (
        held / total,
        f"You have {held} of {total} required skills. Missing: {', '.join(missing)}.",
    )


def _title(title: str, config: Config) -> tuple[float, str]:
    words = title_words(title)
    wanted = [target for name in config.job_titles if (target := title_words(name)) <= words]
    if not config.job_titles:
        return _UNKNOWN, ""
    if not wanted:
        return 0, "The title is not one of your roles."
    share = max(map(len, wanted)) / len(words) if words else 0
    if share == 1:
        return 1, "The title is one of your roles."
    return 0.5 + share / 2, "The title has one of your roles in it."


def _experience(needs: Requirements | None, profile: Profile) -> float:
    if needs is None or profile.years_experience is None:
        return _UNKNOWN
    return 1 if (needs.experience.min_years or 0) <= profile.years_experience else 0.3


def _place(job: JobRow, needs: Requirements | None, profile: Profile) -> tuple[float, str]:
    places = (needs.workplace.locations if needs else []) or [job["location"]]
    mode = (needs.workplace.work_mode if needs else None) or work_mode(job["work_mode"])
    if mode == "Remote" or (not mode and work_mode(" ".join(places)) == "Remote"):
        return 1, "You can work from home."
    home = normalise_location(profile.current_location)
    if home and any(contains_phrase(place_words(place), home) for place in places):
        return 1, "It is in your city."
    return _UNKNOWN, ""
