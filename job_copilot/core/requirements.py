"""What a job description (JD) asks for, with the JD text that proves it."""

from typing import Literal

from pydantic import BaseModel, ConfigDict

from job_copilot.core.text import contains_phrase, normalise


class _Part(BaseModel):
    model_config = ConfigDict(extra="forbid")


class _Quoted(_Part):
    # Copied from the JD. Empty means the JD does not say.
    quote: str = ""


class Experience(_Quoted):
    min_years: float | None = None
    max_years: float | None = None
    excludes_internships: bool = False


class EducationNeeds(_Quoted):
    minimum_degree: Literal["diploma", "bachelor", "master", "doctorate"] | None = None
    graduation_years: list[int] = []


class Workplace(_Quoted):
    work_mode: Literal["Remote", "Hybrid", "Onsite"] | None = None
    locations: list[str] = []


class Authorisation(_Quoted):
    countries: list[str] = []


class Notice(_Quoted):
    max_days: int | None = None


class AnyOfSkills(_Part):
    """One required skill, with its accepted alternatives ("Java or Python")."""

    any_of: list[str]


class Requirements(_Part):
    experience: Experience = Experience()
    education: EducationNeeds = EducationNeeds()
    workplace: Workplace = Workplace()
    authorisation: Authorisation = Authorisation()
    notice: Notice = Notice()
    required_skills: list[AnyOfSkills] = []


def drop_unsupported(needs: Requirements, jd_text: str) -> Requirements:
    """Remove anything the JD does not actually say, so an AI mistake cannot skip a job."""
    jd = normalise(jd_text)

    def keep[T: _Quoted](part: T) -> T:
        return part if contains_phrase(jd, normalise(part.quote)) else type(part)()

    workplace = keep(needs.workplace)
    if not workplace.locations:
        # A place name found in the JD is its own proof, even without a quote.
        named = [p for p in needs.workplace.locations if contains_phrase(jd, normalise(p))]
        workplace = workplace.model_copy(update={"locations": named})

    groups = [
        [skill for skill in group.any_of if contains_phrase(jd, normalise(skill))]
        for group in needs.required_skills
    ]
    return Requirements(
        experience=keep(needs.experience),
        education=keep(needs.education),
        workplace=workplace,
        authorisation=keep(needs.authorisation),
        notice=keep(needs.notice),
        required_skills=[AnyOfSkills(any_of=group) for group in groups if group],
    )
