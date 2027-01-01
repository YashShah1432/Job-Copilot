"""Decide whether a job suits the user. Unknown values never cause a skip."""

import re
import sqlite3
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum
from typing import Any

from job_copilot.core.job_types import JobType, as_text, job_types
from job_copilot.core.jobs import normalise_company, normalise_location
from job_copilot.core.pay import find_pay
from job_copilot.core.places import CITY_ALIASES
from job_copilot.core.requirements import (
    AnyOfSkills,
    Authorisation,
    EducationNeeds,
    Experience,
    Notice,
    Requirements,
    Workplace,
    takes_less_experience,
)
from job_copilot.core.settings import Config, Profile
from job_copilot.core.text import contains_phrase, normalise


class Reason(StrEnum):
    BLACKLISTED_COMPANY = "BLACKLISTED_COMPANY"
    SENIORITY_TAG = "SENIORITY_TAG"
    TITLE_MISMATCH = "TITLE_MISMATCH"
    TOO_OLD = "TOO_OLD"
    EXCLUDED_KEYWORD = "EXCLUDED_KEYWORD"
    EXPERIENCE_MISMATCH = "EXPERIENCE_MISMATCH"
    EDUCATION_MISMATCH = "EDUCATION_MISMATCH"
    WORK_MODE_MISMATCH = "WORK_MODE_MISMATCH"
    LOCATION_MISMATCH = "LOCATION_MISMATCH"
    AUTHORISATION_MISMATCH = "AUTHORISATION_MISMATCH"
    NOTICE_MISMATCH = "NOTICE_MISMATCH"
    JOB_TYPE_MISMATCH = "JOB_TYPE_MISMATCH"
    PAY_MISMATCH = "PAY_MISMATCH"
    SKILLS_MISMATCH = "SKILLS_MISMATCH"
    NO_DESCRIPTION = "NO_DESCRIPTION"
    NOTHING_STATED = "NOTHING_STATED"
    LOW_MATCH = "LOW_MATCH"
    CLOSED = "CLOSED"


@dataclass(frozen=True)
class Listing:
    """What the portal shows about a job. Blank means it does not say."""

    company: str = ""
    title: str = ""
    location: str = ""
    work_mode: str | None = None
    posted_at: datetime | None = None
    job_type: str | None = None


@dataclass
class Verdict:
    reason: Reason | None = None
    detail: str = ""
    notes: list[str] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return self.reason is None


class _Mismatch(Exception):  # noqa: N818 - a result, not an error
    def __init__(self, reason: Reason, detail: str, quote: str = "") -> None:
        self.reason = reason
        self.detail = f'{detail} JD: "{quote}"' if quote else detail


_TITLE_WORDS = {
    "backend": "back end",
    "dev": "engineer",
    "developer": "engineer",
    "engineering": "engineer",
    "frontend": "front end",
    "genai": "generative ai",
    "gen": "generative",
    "ml": "machine learning",
    "fullstack": "full stack",
    "programmer": "engineer",
    "sde": "software engineer",
    "swe": "software engineer",
}
# "SDE 2" or "Engineer 3", but not "Engineer - 2 openings".
_LEVEL = re.compile(
    r"\b(?:sde|swe|engineer|developer|scientist|analyst|level|l) ?[2-9]\b"
    r"(?! (?:year|yr|opening|position|vacanc))"
)
# "AI Engineer | 10+ Years" or "Python Developer (4 to 6 yrs)".
_TITLE_YEARS = re.compile(
    r"(?<![\d.])(\d{1,2})\s*(?:\+|-|\u2013|to)?\s*(?:\d{1,2}\s*)?\+?\s*(?:years?|yrs?)\b", re.I
)
_SKILL_ALIASES = {
    "ai agents": "ai agent",
    "agentic ai": "ai agent",
    "amazon web services": "aws",
    "beautifulsoup4": "beautifulsoup",
    "cascading style sheet": "css",
    "cascading style sheets": "css",
    "css3": "css",
    "data modelling": "data modeling",
    "data visualisation": "data visualization",
    "exploratory data analysis": "eda",
    "extract transform load": "etl",
    "gen ai": "llm",
    "genai": "llm",
    "generative ai": "llm",
    "golang": "go",
    "html5": "html",
    "hyper text markup language": "html",
    "hypertext markup language": "html",
    "ecmascript": "javascript",
    "java script": "javascript",
    "json web token": "jwt",
    "json web tokens": "jwt",
    "js": "javascript",
    "k8s": "kubernetes",
    "large language models": "llm",
    "large language model": "llm",
    "ml": "machine learning",
    "nosql": "mongodb",
    "nosql databases": "mongodb",
    "postgres": "postgresql",
    "powerbi": "power bi",
    "restful web services": "rest api",
    "retrieval augmented generation": "rag",
    "structured query language": "sql",
    "restful apis": "rest api",
    "restful api": "rest api",
    "restful api design": "rest api",
    "sklearn": "scikit learn",
    "ts": "typescript",
    "unit testing": "pytest",
}
# What only says how well, or that it is a language or a library.
_ABOUT_SKILL = re.compile(
    r"^(?:(?:basic|core|advanced|strong|good|microsoft|ms|apache|knowledge of|understanding of"
    r"|proficiency in) )+"
    r"|(?: (?:programming|language|library|framework|software|tool|skill|knowledge|fundamental"
    r"|basic|concept|scripting|script)s?)+$"
    r"|^(?:programming )?(?:language|library|framework|software|tool)s?$"
)
_COUNTRY_ALIASES = {
    "u s": "united states",
    "u s a": "united states",
    "uk": "united kingdom",
    "united states of america": "united states",
    "us": "united states",
    "usa": "united states",
}
# "Remote (US)" is only for people who live there. India is the only country searched for.
_REMOTE_ABROAD = re.compile(r"\s*Remote \((?:.*\W)?(?!IN\b)[A-Z]{2}\)\s*")
_ANYWHERE_WORDS = frozenset(
    ("across", "all", "any", "anywhere", "cities", "in")
    + ("location", "locations", "multiple", "over", "pan")
)
_DEGREE_LEVELS = {"diploma": 1, "bachelor": 2, "master": 3, "doctorate": 4}
_DEGREE_WORDS = {
    "diploma": 1,
    **dict.fromkeys(["ba", "bachelor", "bachelors", "bca", "bcom", "be", "bs", "bsc", "btech"], 2),
    **dict.fromkeys(["ma", "master", "masters", "mba", "mca", "me", "ms", "msc", "mtech"], 3),
    **dict.fromkeys(["doctor", "doctorate", "phd"], 4),
}


def check_listing(listing: Listing, jd_text: str, config: Config, now: datetime) -> Verdict:
    """Free checks that need no AI."""
    try:
        _check_company(listing.company, config)
        _check_title(listing.title, config)
        _check_age(listing.posted_at, config, now)
        _check_type(listing, jd_text, config)
        _check_keywords(f"{listing.title}\n{jd_text}", config)
        _check_pay(jd_text, config)
    except _Mismatch as mismatch:
        return Verdict(mismatch.reason, mismatch.detail)
    return Verdict()


def check_search_result(
    listing: Listing, config: Config, profile: Profile, now: datetime, min_years: float | None
) -> Verdict:
    """What can be decided from a list of search results, before opening the job."""
    verdict = check_listing(listing, "", config, now)
    if not verdict.passed:
        return verdict
    needs = Requirements(experience=Experience(min_years=min_years))
    return check_requirements(listing, needs, config, profile)


def check_requirements(
    listing: Listing, needs: Requirements, config: Config, profile: Profile, jd_text: str = ""
) -> Verdict:
    """Compare the JD with the filters and profile. The JD wins over the portal's listing."""
    notes: list[str] = []
    try:
        _check_title_years(listing.title, profile, jd_text)
        _check_experience(needs.experience, config, profile, jd_text, notes)
        _check_education(needs.education, profile, notes)
        _check_workplace(needs.workplace, listing, config, notes)
        _check_authorisation(needs.authorisation, profile, notes)
        _check_notice(needs.notice, profile, notes)
        _check_skills(needs.required_skills, config, profile, notes)
    except _Mismatch as mismatch:
        return Verdict(mismatch.reason, mismatch.detail, notes)
    return Verdict(notes=notes)


def _check_company(company: str, config: Config) -> None:
    name = normalise_company(company)
    for blocked in config.blacklisted_companies:
        if contains_phrase(name, normalise_company(blocked)):
            raise _Mismatch(Reason.BLACKLISTED_COMPANY, f"{company} is on your blacklist.")


def _check_title(title: str, config: Config) -> None:
    text = normalise(title)
    if not text:
        return
    if config.fresher_mode:
        remaining = f" {text} "
        for exception in config.seniority_exceptions:
            remaining = remaining.replace(f" {normalise(exception)} ", " ")
        remaining = remaining.strip()
        tags = (tag for tag in config.seniority_tags if contains_phrase(remaining, normalise(tag)))
        level = _LEVEL.search(remaining)
        if tag := next(tags, level[0] if level else None):
            raise _Mismatch(Reason.SENIORITY_TAG, f'"{title}" has the senior tag "{tag}".')

    limit = config.max_experience
    if limit is not None and (years := _TITLE_YEARS.search(title)) and int(years[1]) > limit:
        raise _Mismatch(Reason.EXPERIENCE_MISMATCH, f'"{title}" asks for {years[0].strip()}.')

    words = title_words(title)
    targets = [title_words(target) for target in config.job_titles]
    if JobType.INTERNSHIP in config.job_types and job_types(title, None, "") == [
        JobType.INTERNSHIP
    ]:
        # "Machine Learning Intern" is what an engineer for machine learning looks for then.
        targets += [target - {"engineer"} for target in targets if len(target) > 1]
    if targets and not any(target <= words for target in targets):
        raise _Mismatch(Reason.TITLE_MISMATCH, f'"{title}" matches none of your job titles.')


def title_words(title: str) -> set[str]:
    """The words of a title, with one spelling for each: "SDE" is "software engineer"."""
    text = re.sub(r"\b(sde|swe)(?=\d)", r"\1 ", normalise(title))
    return set(" ".join(_TITLE_WORDS.get(word, word) for word in text.split()).split())


def _check_age(posted_at: datetime | None, config: Config, now: datetime) -> None:
    limit = config.posted_within_hours
    if posted_at and limit is not None and now - posted_at >= timedelta(hours=limit):
        raise _Mismatch(Reason.TOO_OLD, f"Posted over {limit} hours ago.")


def _check_type(listing: Listing, jd_text: str, config: Config) -> None:
    found = job_types(listing.title, listing.job_type, jd_text)
    if found and config.job_types and not set(found) & set(config.job_types):
        raise _Mismatch(
            Reason.JOB_TYPE_MISMATCH,
            f"The job type is {as_text(found)}; you look for {as_text(config.job_types)}.",
        )


def is_other_type(job: Mapping[str, Any] | sqlite3.Row, config: Config) -> bool:
    """Whether a job is known to be of a type that the user does not look for now."""
    if not config.job_types:
        return False
    found = job_types(job["title"], job["job_type"], job["jd_text"] or "")
    return bool(found) and not set(found) & set(config.job_types)


def _check_keywords(text: str, config: Config) -> None:
    text = normalise(text)
    for keyword in config.excluded_keywords:
        if contains_phrase(text, normalise(keyword)):
            raise _Mismatch(Reason.EXCLUDED_KEYWORD, f'Contains "{keyword}".')


def _check_title_years(title: str, profile: Profile, jd_text: str) -> None:
    years, held = _TITLE_YEARS.search(title), profile.years_experience
    if years is None or held is None or int(years[1]) <= held:
        return
    if not takes_less_experience(jd_text, held):
        raise _Mismatch(
            Reason.EXPERIENCE_MISMATCH,
            f'"{title}" asks for {years[0].strip()}; you have {held:g}.',
        )


def _check_experience(
    needs: Experience, config: Config, profile: Profile, jd_text: str, notes: list[str]
) -> None:
    if needs.min_years is None and needs.max_years is None:
        notes.append("Experience is not stated.")
        return
    low = needs.min_years or 0
    high = needs.max_years if needs.max_years is not None else float("inf")
    if high < low:
        notes.append(f'Experience is unclear: "{needs.quote}"')
        return
    if needs.max_years is None:
        wanted = f"{low:g}+ years"
    else:
        wanted = f"{low:g} years" if low == high else f"{low:g}-{high:g} years"

    limit = config.max_experience
    if (limit is not None and low > limit) or high < config.min_experience:
        raise _Mismatch(
            Reason.EXPERIENCE_MISMATCH, f"Needs {wanted}, outside your filter.", needs.quote
        )

    total = profile.years_experience
    if total is None:
        notes.append(f"Needs {wanted}, but your profile has no experience filled in.")
        return
    full_time = total if profile.full_time_years is None else profile.full_time_years
    # Internships can meet a minimum, but never make someone too senior for a fresher job.
    counted = full_time if needs.excludes_internships else total
    if counted < low and (accepted := takes_less_experience(jd_text, counted)):
        notes.append(f'Asks for {wanted}, but also takes less experience: "{accepted}"')
        return
    if counted < low or full_time > high:
        kind = " full-time" if needs.excludes_internships else ""
        raise _Mismatch(
            Reason.EXPERIENCE_MISMATCH,
            f"Needs {wanted}{kind}; you have {counted:g}.",
            needs.quote,
        )


def _degree_level(degree: str) -> int | None:
    words = normalise(degree.replace(".", "")).split()
    if len(words) > 1 and len(words[0]) == 1:  # "B Tech"
        words = [words[0] + words[1]]
    return next((_DEGREE_WORDS[word] for word in words if word in _DEGREE_WORDS), None)


def _check_education(needs: EducationNeeds, profile: Profile, notes: list[str]) -> None:
    if needs.minimum_degree:
        levels = [level for e in profile.education if (level := _degree_level(e.degree))]
        if not levels:
            notes.append(f"Needs a {needs.minimum_degree} degree; yours is not known.")
        elif max(levels) < _DEGREE_LEVELS[needs.minimum_degree]:
            raise _Mismatch(
                Reason.EDUCATION_MISMATCH, f"Needs a {needs.minimum_degree} degree.", needs.quote
            )
    if needs.graduation_years:
        batches = ", ".join(map(str, needs.graduation_years))
        years = {e.graduation_year for e in profile.education if e.graduation_year}
        if not years:
            notes.append(f"Only for {batches} graduates; your year is not known.")
        elif years.isdisjoint(needs.graduation_years):
            raise _Mismatch(
                Reason.EDUCATION_MISMATCH, f"Only for {batches} graduates.", needs.quote
            )


def work_mode(text: str | None) -> str | None:
    words = normalise(text or "")
    if "hybrid" in words:
        return "Hybrid"
    if any(term in words for term in ("remote", "work from home", "wfh")):
        return "Remote"
    if any(term in words for term in ("onsite", "on site", "office")):
        return "Onsite"
    return None


def _check_workplace(needs: Workplace, listing: Listing, config: Config, notes: list[str]) -> None:
    mode = needs.work_mode or work_mode(listing.work_mode)
    if mode and mode not in config.work_modes:
        raise _Mismatch(Reason.WORK_MODE_MISMATCH, f"The job is {mode}.", needs.quote)

    places = needs.locations or ([listing.location] if listing.location else [])
    shown = ", ".join(places)
    if listing.location and all(map(_REMOTE_ABROAD.fullmatch, listing.location.split(" / "))):
        raise _Mismatch(Reason.LOCATION_MISMATCH, f"The job is in {listing.location}.")
    if mode == "Remote" or (not mode and any(work_mode(place) == "Remote" for place in places)):
        if places:
            notes.append(f"Remote; check any location limits ({shown}).")
        return
    if not places:
        notes.append("Location is not stated.")
        return
    if not config.preferred_locations:
        return

    wanted = [normalise_location(place) for place in config.preferred_locations]
    found = [place_words(place) for place in places]
    if any(contains_phrase(place, city) for place in found for city in wanted):
        return
    if any(set(place.split()) <= _ANYWHERE_WORDS | {"india"} for place in found):
        notes.append(f"No exact city given ({shown}).")
        return
    raise _Mismatch(Reason.LOCATION_MISMATCH, f"The job is in {shown}.", needs.quote)


def place_words(place: str) -> str:
    return " ".join(CITY_ALIASES.get(word, word) for word in normalise(place).split())


def _check_authorisation(needs: Authorisation, profile: Profile, notes: list[str]) -> None:
    if not needs.countries:
        return

    def country(name: str) -> str:
        text = normalise(name)
        return _COUNTRY_ALIASES.get(text, text)

    wanted = ", ".join(needs.countries)
    if not profile.work_authorised_countries:
        notes.append(f"Needs work authorisation for {wanted}; yours is not known.")
        return
    allowed = {country(name) for name in profile.work_authorised_countries}
    if allowed.isdisjoint(country(name) for name in needs.countries):
        raise _Mismatch(
            Reason.AUTHORISATION_MISMATCH, f"Needs work authorisation for {wanted}.", needs.quote
        )


def _check_notice(needs: Notice, profile: Profile, notes: list[str]) -> None:
    if needs.max_days is None:
        return
    if profile.notice_period_days is None:
        notes.append(f"Needs notice within {needs.max_days} days; yours is not known.")
    elif profile.notice_period_days > needs.max_days:
        raise _Mismatch(
            Reason.NOTICE_MISMATCH,
            f"Needs notice within {needs.max_days} days; yours is {profile.notice_period_days}.",
            needs.quote,
        )


def _check_pay(jd_text: str, config: Config) -> None:
    wanted = config.min_pay_lakhs
    pay = find_pay(jd_text) if wanted else None
    if wanted and pay and pay.lakhs_per_year < wanted:
        raise _Mismatch(
            Reason.PAY_MISMATCH,
            f"Pays up to {pay.lakhs_per_year:.3g} lakhs a year; you want {wanted:g}.",
            pay.quote,
        )


def usual_name(name: str) -> str:
    """One spelling for "React.js", "ReactJS" and "React"; "REST APIs" and "REST API"."""
    text = normalise(name)
    text = _SKILL_ALIASES.get(text, text)
    text = re.sub(r"(?<=\w) ?js$", "", text)
    return " ".join(
        word[:-1] if len(word) > 3 and word.endswith("s") and not word.endswith("ss") else word
        for word in text.split()
    )


def skill_names(skill: str) -> set[str]:
    """The normalised names a text can use for a skill, such as "machine learning" and "ml"."""
    name = normalise(skill.partition(" (")[0])
    names = {name, name.removesuffix("s"), usual_name(name), f"{usual_name(name)}js"}  # "ReactJS"
    return names | {other for other, usual in _SKILL_ALIASES.items() if usual in names}


def asks_for(jd_text: str, skill: str) -> bool:
    """Whether the text names the skill, also by another common name, such as "React" or "ML"."""
    text = normalise(jd_text)
    return any(contains_phrase(text, name) for name in skill_names(skill))


def skill_spellings(skill: str) -> list[str]:
    """The usual names of a skill as jobs and forms write it, the full text first.

    "Cascading Style Sheet (CSS)", "Python (Programming Language)", "Basic SQL knowledge"
    """
    before, _, inside = skill.partition("(")
    parts = [skill, before, inside.partition(")")[0]]
    names = [usual_name(part) for part in parts if normalise(part)]
    names += [usual_name(_ABOUT_SKILL.sub(" ", normalise(part))) for part in parts]
    return [name for name in dict.fromkeys(names) if name]


def has_skill(wanted: str, skills: Iterable[str]) -> bool:
    """Whether one of the skills is the wanted one, going by their names."""
    held = [usual_name(skill) for skill in skills]
    return any(
        contains_phrase(name, mine)
        or contains_phrase(mine, name)
        or name.replace(" ", "") == mine.replace(" ", "")  # "PowerQuery", "Power Query"
        for name in skill_spellings(wanted)
        for mine in held
    )


def missing_skills(needs: list[AnyOfSkills], profile: Profile) -> list[str]:
    """The required skills that the profile does not have, each with its alternatives."""

    def has(group: AnyOfSkills) -> bool:
        return any(
            has_skill(wanted, profile.skills) or usual_name(wanted) in profile.related
            for wanted in group.any_of
        )

    return [" or ".join(group.any_of) for group in needs if not has(group)]


def _check_skills(
    needs: list[AnyOfSkills], config: Config, profile: Profile, notes: list[str]
) -> None:
    if not needs:
        notes.append("Required skills are not stated.")
        return
    if not profile.skills:
        notes.append("Your profile has no skills filled in, so skills were not checked.")
        return

    missing = missing_skills(needs, profile)
    if not missing:
        return
    matched = len(needs) - len(missing)
    summary = f"You have {matched} of {len(needs)} required skills. Missing: {', '.join(missing)}."
    if matched / len(needs) < config.min_skill_match:
        raise _Mismatch(Reason.SKILLS_MISMATCH, summary)
    notes.append(summary)
