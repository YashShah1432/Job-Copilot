"""The user's base resume, stored as `base_resumes/main.json` in the data folder."""

import os
import re
import shutil
from pathlib import Path

from pydantic import BaseModel, ConfigDict

BASE_RESUME = Path("base_resumes") / "main.json"


class _Part(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Link(_Part):
    text: str
    url: str


class Contact(_Part):
    name: str
    phone: str
    email: str
    city: str
    links: list[Link] = []


class Experience(_Part):
    company: str
    role: str
    dates: str
    location: str
    # Most important first: the end of the list is cut if the page is full.
    bullets: list[str]
    # False while the user has not yet checked points that were drafted for them.
    confirmed: bool = True


class Project(_Part):
    name: str
    link: Link | None = None
    technologies: list[str]
    bullets: list[str]


class SkillGroup(_Part):
    name: str
    skills: list[str]


class School(_Part):
    institution: str
    degree: str
    dates: str
    location: str


class Achievement(_Part):
    title: str
    detail: str


class Resume(_Part):
    contact: Contact
    summary: str
    experience: list[Experience]
    projects: list[Project]
    skills: list[SkillGroup]
    education: list[School]
    achievements: list[Achievement] = []

    @property
    def unconfirmed(self) -> list[Experience]:
        return [job for job in self.experience if not job.confirmed]


def current_job(resume: Resume) -> Experience | None:
    """Where the user works now, if the dates in the resume say so."""
    now = re.compile(r"\b(?:present|current|now|today|ongoing)\s*$", re.I)
    return next((job for job in resume.experience if now.search(job.dates)), None)


def load_resume(data_dir: Path) -> Resume:
    path = data_dir / BASE_RESUME
    if not path.exists():
        raise ValueError(f"No base resume found at {path}")
    return Resume.model_validate_json(path.read_text(encoding="utf-8-sig"))


def save_resume(data_dir: Path, resume: Resume) -> None:
    """Replace the base resume in one step, keeping the previous version as `.bak`."""
    path = data_dir / BASE_RESUME
    shutil.copy2(path, path.with_name(f"{path.name}.bak"))
    temporary = path.with_name(f"{path.name}.tmp")
    temporary.write_text(resume.model_dump_json(indent=2), encoding="utf-8")
    os.replace(temporary, path)
