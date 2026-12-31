"""Tell internships, contracts and other kinds of employment apart, by code and not by AI."""

import re
from collections.abc import Iterable
from enum import StrEnum

from job_copilot.core.text import normalise


class JobType(StrEnum):
    FULL_TIME = "Full-time"
    INTERNSHIP = "Internship"
    CONTRACT = "Contract"
    PART_TIME = "Part-time"
    TEMPORARY = "Temporary"
    FREELANCE = "Freelance"


# How sites and employers name them, in the order in which they are shown.
_NAMES = {
    JobType.FULL_TIME: r"full ?time|fulltime|permanent|regular",
    JobType.INTERNSHIP: r"interns?|internships?|apprentices?|apprenticeships?|industrial training",
    JobType.CONTRACT: r"contract(?:or|ual|ors)?|c2h|fixed term|third party payroll",
    JobType.PART_TIME: r"part ?time|parttime",
    JobType.TEMPORARY: r"temporary|temp|seasonal|per diem",
    JobType.FREELANCE: r"freelance(?:rs?)?|gig",
}
# "Contract Manager" and "Smart Contract Developer" are no contracts.
_OTHER_CONTRACTS = re.compile(
    r"\bsmart contracts?\b|\bcontracts? (?:manage\w*|specialist|analyst|administrat\w+|lifecycle"
    r"|review\w*|negotiat\w+|law\w*|executive|testing|coordinator|officer)\b"
)
# "Job Type: Full-time, Permanent", also with the answer on the next line.
_LABELLED = re.compile(
    r"^\W*(?:employment|job|position|engagement|contract|role|hiring)[ -]?(?:type|nature|status)"
    r"\s*(?:[:\-\u2013]\s*|\n\s*)([^\n]{3,80})$"
    r"|^\W*(?:type|nature) of (?:employment|job|contract|engagement)\s*(?:[:\-\u2013]\s*|\n\s*)"
    r"([^\n]{3,80})$",
    re.IGNORECASE | re.MULTILINE,
)
# "AI Engineer | Freelance | 100% remote" at the start of a text.
_BETWEEN = re.compile(r"[|\u00b7\u2022]")
MAX_START = 500
_MONTHS = r"(?:\d+|three|six|twelve)(?: ?(?:to|-|\u2013) ?\d+)?[ -]?months?"
# What a description says of the job itself, and not of earlier jobs or other employees.
_SAID = {
    JobType.INTERNSHIP: re.compile(
        rf"\b(?:this|our|the) (?:is an? )?(?:\w+[ -]){{0,3}}internship (?:is|will|runs|lasts|offers"
        r"|program(?:me)?|opportunity|role|position)\b"
        r"|\bthis is an? (?:[\w-]+ ){0,4}(?:internship|apprenticeship)\b"
        rf"|\b{_MONTHS} (?:paid |unpaid |remote |full[ -]time )*(?:internship|apprenticeship)\b"
        r"|\binternship (?:duration|period|stipend|tenure)\b"
        r"|^\W*stipend\s*[:\-\u2013]"
        r"|\b(?:hiring|looking for|seeking|join us as) (?:an? )?(?:[\w/&-]+ ){0,5}interns?\b",
        re.IGNORECASE | re.MULTILINE,
    ),
    JobType.CONTRACT: re.compile(
        rf"\b(?:this is an? )(?:[\w-]+ ){{0,4}}contract(?:ual)?\b(?! (?:manage|review))"
        rf"|\b{_MONTHS} (?:[\w-]+ ){{0,2}}contract\b"
        r"|\bcontract (?:duration|period|length|tenure)\b"
        rf"|\bcontract\s*[:\-\u2013(]\s*{_MONTHS}"
        r"|\bcontract[ -]to[ -](?:hire|perm\w*)\b|\bC2H\b"
        r"|\bon (?:an? )?(?:[\w-]+ ){0,2}contract(?:ual)?(?: basis| role| position)\b"
        r"|\bcontract(?:ual)? (?:role|position|job|opportunity|engagement)\b",
        re.IGNORECASE,
    ),
    JobType.PART_TIME: re.compile(
        r"\b(?:this is an? |on an? )(?:[\w-]+ ){0,4}part[ -]time\b"
        r"|\bpart[ -]time (?:role|position|job|opportunity|basis)\b",
        re.IGNORECASE,
    ),
    JobType.FREELANCE: re.compile(
        r"\b(?:this is an? |on an? )(?:[\w-]+ ){0,4}freelance\b"
        r"|\bfreelance (?:role|position|job|opportunity|basis|project|engagement)\b"
        r"|\b(?:hiring|looking for|seeking) (?:an? )?(?:[\w/&-]+ ){0,4}freelancers?\b",
        re.IGNORECASE,
    ),
    JobType.TEMPORARY: re.compile(
        r"\b(?:this is an? |on an? )(?:[\w-]+ ){0,4}temporary\b"
        r"|\btemporary (?:role|position|job|opportunity|basis)\b",
        re.IGNORECASE,
    ),
}


def types_named(text: object) -> list[JobType]:
    """The types in a short text of a site, such as "Full-time, Contract", or in a list of them."""
    parts = text if isinstance(text, list | tuple) else [text]
    # "FULL_TIME" and "FullTime".
    spelled = " ".join(re.sub(r"([a-z])([A-Z])", r"\1 \2", str(part or "")) for part in parts)
    words = _OTHER_CONTRACTS.sub(" ", normalise(spelled.replace("_", " ")))
    return [kind for kind, names in _NAMES.items() if re.search(rf"\b(?:{names})\b", words)]


def as_text(types: Iterable[JobType]) -> str:
    return ", ".join(types)


def job_types(title: str, stated: str | None, jd_text: str) -> list[JobType]:
    """What kind of employment a job is. Empty if nothing is known yet.

    The title and the description win over what the site says, since sites often call every job
    full-time. A description that says nothing at all is of a full-time job.
    """
    # "AI Engineer - Full time" says it too, but "Regular Expressions Engineer" does not.
    named: list[JobType] = [kind for kind in types_named(title) if kind is not JobType.FULL_TIME]
    if named:
        return named
    for match in _LABELLED.finditer(jd_text):
        if labelled := types_named(match[1] or match[2]):
            return labelled
    for line in jd_text[:MAX_START].splitlines():
        parts = [normalise(part) for part in _BETWEEN.split(line)]
        if len(parts) > 2 and (between := [k for k in _NAMES if _is_name(k, parts)]):
            return between
    if said := [kind for kind, wording in _SAID.items() if wording.search(jd_text)]:
        return said
    if known := types_named(stated):
        return known
    return [JobType.FULL_TIME] if jd_text.strip() else []


def _is_name(kind: JobType, parts: list[str]) -> bool:
    return any(re.fullmatch(_NAMES[kind], part) for part in parts)
