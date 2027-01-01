"""The user's filters (`config.json`) and profile (`profile.json`)."""

import hashlib
import json
import os
import shutil
from collections.abc import Iterable
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, field_validator, model_validator

from job_copilot.core.company_boards import board_from_link
from job_copilot.core.job_types import JobType
from job_copilot.core.job_url import PORTAL_DOMAINS

SENIORITY_TAGS = [
    "senior",
    "sr",
    "lead",
    "manager",
    "director",
    "principal",
    "staff",
    "head",
    "architect",
    "vp",
    "vice president",
    "chief",
    "ii",
    "iii",
    "iv",
    "distinguished",
]
# Added after lists like these were saved.
_NEW_SENIORITY_TAGS = {"distinguished"}


# Count up when the checks themselves change, so that saved jobs are judged again. That is free.
RULES = 2


class _Settings(BaseModel):
    # Reject unknown names, so a typo is reported instead of silently ignored.
    model_config = ConfigDict(extra="forbid")


class Config(_Settings):
    """What the user wants. An empty list means no restriction."""

    enabled_portals: list[str] = Field(default_factory=lambda: list(PORTAL_DOMAINS))
    job_titles: list[str] = []
    preferred_locations: list[str] = []
    work_modes: list[Literal["Remote", "Hybrid", "Onsite"]] = ["Remote", "Hybrid", "Onsite"]
    # Internship, contract and so on, chosen for each search. Empty means every kind.
    job_types: list[JobType] = [JobType.FULL_TIME]
    # Whether the user chose them. Only then does an empty list mean every kind.
    job_types_chosen: bool = False
    min_experience: float = Field(default=0, ge=0)
    max_experience: float | None = Field(default=None, ge=0)
    posted_within_hours: int | None = Field(default=None, ge=1)
    # Instead of the limit above, for sites where new jobs are rare.
    posted_within_hours_by_site: dict[str, Annotated[int, Field(ge=1)]] = {}
    blacklisted_companies: list[str] = []
    excluded_keywords: list[str] = []
    fresher_mode: bool = False
    seniority_tags: list[str] = Field(default_factory=lambda: list(SENIORITY_TAGS))
    seniority_exceptions: list[str] = ["lead generation", "management trainee"]
    # In lakhs of rupees per year. Only jobs that state a lower pay are skipped.
    min_pay_lakhs: float | None = Field(default=None, ge=0)
    # Share of a job's required skills the user must have.
    min_skill_match: float = Field(default=0.5, ge=0, le=1)
    # The match score from which a checked job is worth showing. 0 shows every suitable job.
    min_match_percent: int = Field(default=50, ge=0, le=100)
    repost_window_days: int = Field(default=45, ge=0)
    # Started applications per portal. Portals restrict accounts that apply to many jobs quickly.
    max_applications_per_day: int = Field(default=5, ge=0)
    # Instead of the limit above. Naukri states 50 a day. LinkedIn only says that there is a limit,
    # and most users report 50.
    max_applications_per_day_by_site: dict[str, Annotated[int, Field(ge=0)]] = Field(
        default_factory=lambda: {"linkedin": 50, "naukri": 50}
    )
    # Job titles searched per portal each time, for the same reason.
    max_searches_per_run: int = Field(default=5, ge=0)
    # Resumes that `--prepare` makes for the best jobs, before the user looks at them.
    resumes_in_advance: int = Field(default=5, ge=0)
    # Prepared applications on company sites that are filled in side by side. 1 means one by one.
    forms_at_once: int = Field(default=5, ge=1, le=10)
    # Naukri sends the resume in the profile. True puts the one for the job there unasked.
    replace_naukri_resume: bool = False
    # Days without an answer before the dashboard offers to write a reminder.
    follow_up_days: int = Field(default=7, ge=1)
    daily_ai_budget_usd: Decimal = Field(default=Decimal(1), ge=0)
    priority_urls: list[str] = []
    # Links of companies' lists of openings, on Greenhouse, Lever, Ashby or SmartRecruiters.
    watched_companies: list[str] = []
    # Companies leave openings online for months, and old ones are rarely worth the time.
    watched_within_days: int | None = Field(default=30, ge=1)
    # How the dashboard looks.
    look: Literal["night", "day"] = "night"

    @model_validator(mode="before")
    @classmethod
    def _limit_in_days(cls, data: object) -> object:
        """Older files give the age limit in days."""
        if isinstance(data, dict) and "posted_within_days" in data:
            data = dict(data)
            days = data.pop("posted_within_days")
            if isinstance(days, int):
                data.setdefault("posted_within_hours", max(days, 1) * 24)
        return data

    @model_validator(mode="after")
    def _full_time_at_first(self) -> Self:
        """Older files have an empty list, although nobody chose that."""
        if not self.job_types and not self.job_types_chosen:
            self.job_types = [JobType.FULL_TIME]
        return self

    @field_validator(
        "posted_within_hours_by_site", "max_applications_per_day_by_site", mode="before"
    )
    @classmethod
    def _without_empty_limits(cls, limits: object) -> object:
        if isinstance(limits, dict):
            return {site: limit for site, limit in limits.items() if limit is not None}
        return limits

    @field_validator(
        "enabled_portals", "posted_within_hours_by_site", "max_applications_per_day_by_site"
    )
    @classmethod
    def _known_portals[T: (list[str], dict[str, int])](cls, portals: T) -> T:
        if unknown := set(portals) - set(PORTAL_DOMAINS):
            raise ValueError(f"unknown portals: {', '.join(sorted(unknown))}")
        return portals

    @field_validator("seniority_tags")
    @classmethod
    def _newest_tags(cls, tags: list[str]) -> list[str]:
        """A saved list that the user never changed gets the words added since."""
        is_untouched = set(tags) == set(SENIORITY_TAGS) - _NEW_SENIORITY_TAGS
        return list(SENIORITY_TAGS) if is_untouched else tags

    @field_validator("watched_companies")
    @classmethod
    def _known_boards(cls, links: list[str]) -> list[str]:
        if unknown := [link for link in links if board_from_link(link) is None]:
            raise ValueError(f"not a list of openings that can be read: {', '.join(unknown)}")
        return links

    @model_validator(mode="after")
    def _experience_range(self) -> Self:
        if self.max_experience is not None and self.max_experience < self.min_experience:
            raise ValueError("max_experience is below min_experience")
        return self

    def applications_per_day(self, site: str) -> int:
        return self.max_applications_per_day_by_site.get(site, self.max_applications_per_day)

    def for_sites(self, sites: Iterable[str]) -> Self:
        """The settings for a job on these sites, which has the longest of their age limits."""
        by_site, general = self.posted_within_hours_by_site, self.posted_within_hours
        limits = [by_site.get(site, general) for site in sites]
        hours = [limit for limit in limits if limit is not None]
        longest = max(hours) if limits and len(hours) == len(limits) else None
        return self.model_copy(update={"posted_within_hours": longest if limits else general})


class Education(_Settings):
    degree: str
    field: str = ""
    institution: str = ""
    graduation_year: int | None = None


class Profile(_Settings):
    """Who the user is. None or an empty list means not filled in yet."""

    # Total, including internships.
    years_experience: float | None = Field(default=None, ge=0)
    # Without internships. None means all of the total is full-time.
    full_time_years: float | None = Field(default=None, ge=0)
    skills: list[str] = []
    education: list[Education] = []
    current_location: str = ""
    notice_period_days: int | None = Field(default=None, ge=0)
    work_authorised_countries: list[str] = []
    # Skills that one of the user's covers, such as VLOOKUP by Excel (`core/skills.py`). Not saved.
    _related: dict[str, str] = PrivateAttr(default_factory=dict)
    # Those of them that are a general name, such as relational databases for MySQL.
    _general: frozenset[str] = PrivateAttr(default=frozenset())

    @property
    def related(self) -> dict[str, str]:
        """The user's own skill, by the usual name of one that it covers."""
        return self._related

    @related.setter
    def related(self, links: dict[str, str]) -> None:
        self._related = links

    @property
    def general(self) -> frozenset[str]:
        return self._general

    @general.setter
    def general(self, names: frozenset[str]) -> None:
        self._general = names


def load_settings[T: BaseModel](path: Path, model: type[T]) -> T:
    """Read settings, or return defaults if the file does not exist."""
    if not path.exists():
        return model()
    return model.model_validate_json(path.read_text(encoding="utf-8-sig"))


def save_settings(path: Path, settings: BaseModel) -> None:
    """Replace the file in one step, keeping the previous version as `.bak`."""
    if path.exists():
        shutil.copy2(path, path.with_name(f"{path.name}.bak"))
    temporary = path.with_name(f"{path.name}.tmp")
    data = settings.model_dump(mode="json")
    temporary.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(temporary, path)


def filter_hash(config: Config, profile: Profile) -> str:
    """Changes when a job skipped earlier might now pass."""
    filters = config.model_dump(
        mode="json",
        exclude={
            "enabled_portals",
            "priority_urls",
            "watched_companies",
            "watched_within_days",
            "repost_window_days",
            "daily_ai_budget_usd",
            "max_applications_per_day",
            "max_applications_per_day_by_site",
            "max_searches_per_run",
            "resumes_in_advance",
            "forms_at_once",
            "replace_naukri_resume",
            "follow_up_days",
            "job_types_chosen",
            "look",
        },
    )
    data = json.dumps([filters, profile.model_dump(mode="json"), RULES], sort_keys=True)
    return hashlib.sha256(data.encode()).hexdigest()
