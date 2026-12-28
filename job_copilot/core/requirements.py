"""What a job description (JD) asks for, with the JD text that proves it."""

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict

from job_copilot.core.text import contains_phrase, normalise

_NUMBER = re.compile(r"\d|\b(?:one|two|three|four|five|six|seven|eight|nine|ten)\b", re.I)

# "2 to 4 years (people with 1 to 2 years will also be considered)", "Freshers can apply"
_LESS_EXPERIENCE = re.compile(
    r"(?:(?P<years>\d+(?:\.\d+)?)\s*(?:\+|(?:-|–|to)\s*\d+)?\s*\+?\s*(?:years?|yrs?)"
    r"|\b(?:freshers?|(?:fresh|recent|new) (?:graduates?|grads?)))\b"
    r"[^\d]{0,60}?\b(?:also (?:be )?(?:considered|welcome|accepted|eligible|apply)"
    r"|(?:can|may) (?:also )?apply|(?:is|are) (?:welcome|eligible|encouraged))\b",
    re.I,
)
_REFUSED = re.compile(r"\bnot\b|n[\u2019']t\b|\bnever\b", re.I)
# "1 year of Docker will also be considered a plus" is not about the years a job asks for.
_OTHER_YEARS = re.compile(r"\b(?:plus|advantage|bonus|asset|gap|break)\b", re.I)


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


def takes_less_experience(jd_text: str, years: float) -> str | None:
    """The words with which a JD also accepts people who have only this many years."""
    for sentence in re.split(r"[.!?;]\s|\n", jd_text):
        for match in _LESS_EXPERIENCE.finditer(sentence):
            before = sentence[max(0, match.start() - 25) : match.start()]
            if _REFUSED.search(before + match[0]) or _OTHER_YEARS.search(sentence):
                continue
            if float(match["years"] or 0) <= years:
                return match[0]
    return None


def drop_unsupported(needs: Requirements, jd_text: str) -> Requirements:
    """Remove anything the JD does not actually say, so an AI mistake cannot skip a job."""
    jd = normalise(jd_text)

    def keep[T: _Quoted](part: T) -> T:
        return part if contains_phrase(jd, normalise(part.quote)) else type(part)()

    experience = keep(needs.experience)
    if experience.min_years and not _NUMBER.search(experience.quote):
        # "Experience with Python" does not ask for a number of years.
        experience = Experience()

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
        experience=experience,
        education=keep(needs.education),
        workplace=workplace,
        authorisation=keep(needs.authorisation),
        notice=keep(needs.notice),
        required_skills=[AnyOfSkills(any_of=group) for group in groups if group],
    )
