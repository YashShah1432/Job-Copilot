"""The user's jobs in the order that forms want them: the newest first."""

import calendar
import re
from dataclasses import dataclass

from job_copilot.core.jobs import normalise_company
from job_copilot.core.resume import Experience, Resume

_MONTHS = {name[:3].casefold(): number for number, name in enumerate(calendar.month_name) if number}
_NOW = re.compile(r"\b(?:present|current(?:ly)?|now|today|ongoing|till date)\b", re.IGNORECASE)
_POINT = re.compile(r"(?:([A-Za-z]{3,9})\.?,? *['\u2019]?|(\d{1,2})[/.-])?((?:19|20)\d{2})\b")
# Courses and trials that are on a resume, but are no employment that a form asks for.
_NO_EMPLOYMENT = re.compile(r"\bvirtual\b", re.IGNORECASE)


@dataclass(frozen=True, order=True)
class Month:
    year: int
    month: int

    @property
    def name(self) -> str:
        return calendar.month_name[self.month]


@dataclass(frozen=True)
class PastJob:
    company: str
    title: str
    start: Month
    end: Month | None  # None while the user works there
    location: str
    points: tuple[str, ...]
    is_employment: bool = True

    @property
    def is_current(self) -> bool:
        return self.end is None


def work_history(resume: Resume) -> list[PastJob]:
    """Every job whose dates can be read, the newest first."""
    jobs = [job for entry in resume.experience if (job := _read(entry))]
    latest = Month(9999, 12)
    return sorted(jobs, key=lambda job: (job.end or latest, job.start), reverse=True)


def _read(entry: Experience) -> PastJob | None:
    """Both months must be known, since a guessed one would be wrong in an application."""
    points = [_month(found) for found in _POINT.finditer(entry.dates)]
    is_current = bool(_NOW.search(entry.dates))
    if None in points or len(points) != (1 if is_current else 2):
        return None
    months = [point for point in points if point]
    return PastJob(
        company=entry.company,
        title=re.sub(r"\s+[\u2013\u2014]\s+", " - ", entry.role),
        start=months[0],
        end=None if is_current else months[1],
        location=entry.location,
        points=tuple(entry.bullets),
        is_employment=not _NO_EMPLOYMENT.search(f"{entry.role} {entry.location}"),
    )


def _month(found: re.Match[str]) -> Month | None:
    word, number, year = found.groups()
    month = _MONTHS.get((word or "")[:3].casefold()) or int(number or 0)
    return Month(int(year), month) if 1 <= month <= 12 else None


def is_same_company(one: str, other: str) -> bool:
    """ "Acme Technologies India Pvt. Ltd." and "Acme Technologies India (OPC) Private Limited" """
    first, second = (normalise_company(re.sub(r"\(.*?\)", " ", name)) for name in (one, other))
    if not first or not second:
        return False
    short, long = sorted((first, second), key=len)
    return f"{long} ".startswith(f"{short} ") and len(short) >= 4
