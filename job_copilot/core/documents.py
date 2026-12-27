"""What was written for one job besides its resume: the cover letter and the interview sheet."""

import sqlite3
from typing import Literal

from pydantic import BaseModel, ValidationError

from job_copilot.core.database import utc_text
from job_copilot.core.filters import asks_for
from job_copilot.core.requirements import Requirements
from job_copilot.core.resume import Resume


class CoverLetter(BaseModel):
    text: str


class SkillProof(BaseModel):
    """A skill the job requires, and where the resume shows it. No points mean it does not."""

    skill: str
    points: list[str]


class InterviewQuestion(BaseModel):
    question: str
    # Points of the resume to talk about in the answer.
    points: list[str]


class InterviewSheet(BaseModel):
    introduction: str
    skills: list[SkillProof]
    questions: list[InterviewQuestion]
    to_ask: list[str]


type Kind = Literal["COVER_LETTER", "INTERVIEW_SHEET"]
_KINDS: dict[type[BaseModel], Kind] = {
    CoverLetter: "COVER_LETTER",
    InterviewSheet: "INTERVIEW_SHEET",
}


def load_document[T: BaseModel](
    conn: sqlite3.Connection, job_id: int, document: type[T]
) -> T | None:
    row = conn.execute(
        "SELECT content_json FROM documents WHERE job_id = ? AND kind = ?",
        (job_id, _KINDS[document]),
    ).fetchone()
    try:
        return document.model_validate_json(row["content_json"]) if row else None
    except ValidationError:  # saved by an older version
        return None


def save_document(conn: sqlite3.Connection, job_id: int, document: BaseModel) -> None:
    """Replaces the earlier one of the same kind."""
    conn.execute(
        "INSERT OR REPLACE INTO documents (job_id, kind, content_json, created_at)"
        " VALUES (?, ?, ?, ?)",
        (job_id, _KINDS[type(document)], document.model_dump_json(), utc_text()),
    )


def delete_document(conn: sqlite3.Connection, job_id: int, document: type[BaseModel]) -> None:
    conn.execute("DELETE FROM documents WHERE job_id = ? AND kind = ?", (job_id, _KINDS[document]))


def resume_points(resume: Resume) -> list[str]:
    """Every point of the resume, with the place where the work was done."""
    return [
        *(f"{job.company}: {point}" for job in resume.experience for point in job.bullets),
        *(f"{project.name}: {point}" for project in resume.projects for point in project.bullets),
    ]


def prove_skills(needs: Requirements, resume: Resume) -> list[SkillProof]:
    """For each required skill, the points that show it. Only words that are in the resume."""
    # A project shows its technologies, even if no point names them.
    points = [
        (f"{job.company}: {point}", point) for job in resume.experience for point in job.bullets
    ]
    for project in resume.projects:
        used = ", ".join(project.technologies)
        points += [(f"{project.name}: {point}", point) for point in project.bullets]
        points += [(f"{project.name}: {project.bullets[0]}", used)] if project.bullets else []
    listed = ", ".join(skill for group in resume.skills for skill in group.skills)
    proofs = []
    for group in needs.required_skills:
        shown = [
            shown for shown, text in points if any(asks_for(text, skill) for skill in group.any_of)
        ]
        if not shown and any(asks_for(listed, skill) for skill in group.any_of):
            shown = ["It is in the skills section of your resume, without an example."]
        proofs.append(
            SkillProof(skill=" or ".join(group.any_of), points=list(dict.fromkeys(shown))[:3])
        )
    return proofs
