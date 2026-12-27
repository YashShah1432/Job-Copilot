"""What the saved jobs tell about the search: missing skills, and what leads to answers."""

import json
import sqlite3
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

from pydantic import ValidationError

from job_copilot.core.filters import Reason, asks_for, missing_skills, title_words, usual_name
from job_copilot.core.jobs import JobStatus
from job_copilot.core.replies import DECISIVE, GOOD_NEWS, ReplyKind, standing
from job_copilot.core.requirements import AnyOfSkills, Requirements
from job_copilot.core.settings import Config, Profile

MAX_SHOWN = 10

# Jobs that were left out for another reason than skills would not be open with more skills either.
_REACHABLE = (
    JobStatus.READY,
    JobStatus.AWAITING_REVIEW,
    JobStatus.APPLIED,
    JobStatus.SKIPPED_BY_USER,
)
_AI_WORDS = frozenset(
    ["ai", "llm", "nlp", "generative", "genai", "learning", "vision", "mlops", "prompt"]
)
_DATA_WORDS = frozenset(["data", "analyst", "analytics", "bi", "mis", "reporting"])
_SOFTWARE_WORDS = frozenset(
    ["engineer", "software", "web", "stack", "end", "python", "java", "backend", "frontend"]
)


@dataclass
class SkillGap:
    skill: str
    jobs: int = 0
    # Jobs that were left out, and would suit the user with this one skill more.
    opens: int = 0


@dataclass
class Results:
    name: str
    found: int = 0
    suitable: int = 0
    applied: int = 0
    answered: int = 0
    good: int = 0


@dataclass
class Insights:
    jobs_read: int
    gaps: list[SkillGap]
    strengths: list[SkillGap]
    sites: list[Results]
    kinds: list[Results]
    left_out: list[tuple[str, int]]
    total: Results = field(default_factory=lambda: Results("All"))


def insights(conn: sqlite3.Connection, config: Config, profile: Profile) -> Insights:
    jobs = [dict(row) for row in conn.execute(_JOBS)]
    kinds: dict[int, list[ReplyKind]] = defaultdict(list)
    for row in conn.execute(
        "SELECT job_id, kind FROM replies WHERE job_id IS NOT NULL"
        " ORDER BY received_at DESC, id DESC"
    ):
        kinds[row["job_id"]].append(ReplyKind(row["kind"]))
    for job in jobs:
        job["standing"] = standing(kinds[job["id"]])
    read = [(job, needs) for job in jobs if (needs := _needs(job)) and _is_reachable(job)]
    return Insights(
        jobs_read=len(read),
        gaps=_gaps(read, config, profile),
        strengths=_strengths(read, profile),
        sites=_results(jobs, lambda job: job["portal"] or ""),
        kinds=_results(jobs, lambda job: kind_of_job(job["title"])),
        left_out=Counter(
            job["reason_code"] for job in jobs if job["status"] == JobStatus.SKIPPED_FILTER
        ).most_common(),
        total=next(iter(_results(jobs, lambda _: "All")), Results("All")),
    )


_JOBS = """
SELECT id, title, status, reason_code, requirements_json, jd_text,
  (SELECT portal FROM job_sources WHERE job_id = jobs.id ORDER BY id LIMIT 1) AS portal
FROM jobs
"""


def kind_of_job(title: str) -> str:
    """Which of the resume's directions suits a title: AI, data, software, or something else."""
    words = title_words(title)
    for kind, signs in (("ai", _AI_WORDS), ("data", _DATA_WORDS), ("software", _SOFTWARE_WORDS)):
        if words & signs:
            return kind
    return "other"


def _needs(job: dict[str, Any]) -> list[AnyOfSkills] | None:
    try:
        saved = json.loads(job["requirements_json"] or "null")
        return Requirements.model_validate(saved).required_skills if saved else None
    except (ValidationError, ValueError):  # saved by an older version
        return None


def _is_reachable(job: dict[str, Any]) -> bool:
    return job["status"] in _REACHABLE or job["reason_code"] == Reason.SKILLS_MISMATCH


def _gaps(
    read: list[tuple[dict[str, Any], list[AnyOfSkills]]], config: Config, profile: Profile
) -> list[SkillGap]:
    found: dict[str, SkillGap] = {}
    for job, needs in read:
        lacking = [group for group in needs if missing_skills([group], profile)]
        held = len(needs) - len(lacking)
        would_fit = (held + 1) / len(needs) >= config.min_skill_match if needs else False
        # Any one of the alternatives would do, so each of them counts.
        named = {usual_name(skill): skill for group in lacking for skill in group.any_of}
        for key, skill in named.items():
            gap = found.setdefault(key, SkillGap(skill))
            gap.jobs += 1
            gap.opens += would_fit and job["reason_code"] == Reason.SKILLS_MISMATCH
    return sorted(found.values(), key=lambda gap: (-gap.opens, -gap.jobs, gap.skill))[:MAX_SHOWN]


def _strengths(
    read: list[tuple[dict[str, Any], list[AnyOfSkills]]], profile: Profile
) -> list[SkillGap]:
    """The user's own skills that jobs ask for most."""
    counted = [
        SkillGap(skill, sum(asks_for(job["jd_text"] or "", skill) for job, _ in read))
        for skill in profile.skills
    ]
    asked = [skill for skill in counted if skill.jobs]
    return sorted(asked, key=lambda skill: -skill.jobs)[:MAX_SHOWN]


def _results(
    jobs: Iterable[dict[str, Any]], name_of: Callable[[dict[str, Any]], str]
) -> list[Results]:
    groups: dict[str, Results] = {}
    for job in jobs:
        group = groups.setdefault(name_of(job), Results(name_of(job)))
        applied = job["status"] == JobStatus.APPLIED
        group.found += 1
        group.suitable += job["status"] in _REACHABLE
        group.applied += applied
        group.answered += applied and job["standing"] in DECISIVE
        group.good += applied and job["standing"] in GOOD_NEWS
    return sorted(groups.values(), key=lambda g: (-g.good, -g.answered, -g.applied, -g.suitable))
