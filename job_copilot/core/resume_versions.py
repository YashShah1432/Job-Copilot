"""What may change in the resume from job to job, stored as `base_resumes/versions.json`.

A text is used only after the user has called exactly this text true.
"""

from collections.abc import Sequence
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict

from job_copilot.core.resume import Project, SkillGroup
from job_copilot.core.settings import Profile, load_settings, save_settings
from job_copilot.core.text import normalise

VERSIONS = Path("base_resumes") / "versions.json"

Focus = Literal["ai", "data", "software"]


class _Part(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PointVersions(_Part):
    """One point of the resume in other words, for jobs with this focus. Empty if there is none."""

    # Word for word as in the resume, so versions of a point that has changed are not used.
    point: str
    ai: str = ""
    data: str = ""
    software: str = ""

    def texts(self) -> dict[Focus, str]:
        every: dict[Focus, str] = {"ai": self.ai, "data": self.data, "software": self.software}
        return {focus: text for focus, text in every.items() if text}


class Versions(_Part):
    points: list[PointVersions] = []
    # Other endings of the summary.
    closings: list[str] = []
    # Projects that can take the place of those in the base resume.
    projects: list[Project] = []
    # Shown only when the job asks for them.
    skills: list[SkillGroup] = []
    # The texts that the user called true, word for word.
    confirmed: list[str] = []

    def of(self, point: str) -> dict[Focus, str]:
        """The other versions of a point."""
        return next((entry.texts() for entry in self.points if entry.point == point), {})

    def texts(self) -> list[str]:
        """Everything the user has to check."""
        texts = [text for entry in self.points for text in entry.texts().values()] + self.closings
        texts += [text for project in self.projects for text in _claims(project)]
        texts += [skill for group in self.skills for skill in group.skills]
        return list(dict.fromkeys(texts))

    @property
    def unconfirmed(self) -> list[str]:
        return [text for text in self.texts() if text not in self.confirmed]

    def confirmed_only(self) -> "Versions":
        """Without the texts that the user has not checked. A project counts only as a whole."""

        def known(texts: list[str]) -> list[str]:
            return [text for text in texts if text in self.confirmed]

        return Versions(
            points=[
                PointVersions(
                    point=entry.point,
                    **{focus: text for focus, text in entry.texts().items() if known([text])},
                )
                for entry in self.points
            ],
            closings=known(self.closings),
            projects=[p for p in self.projects if known(_claims(p)) == _claims(p)],
            skills=[SkillGroup(name=g.name, skills=known(g.skills)) for g in self.skills],
            confirmed=self.confirmed,
        )


def _claims(project: Project) -> list[str]:
    return [f"{project.name} ({', '.join(project.technologies)})", *project.bullets]


def load_versions(data_dir: Path) -> Versions:
    return load_settings(data_dir / VERSIONS, Versions)


def save_versions(data_dir: Path, versions: Versions, *, confirm: bool) -> None:
    """Save the texts. `confirm` means that the user has just called every one of them true."""
    if confirm:
        versions.confirmed = versions.texts()
        # A skill on the resume must also count when a job is checked.
        path = data_dir / "profile.json"
        profile = load_settings(path, Profile)
        held = {normalise(skill) for skill in profile.skills}
        extra = [skill for group in versions.skills for skill in group.skills]
        if new := [skill for skill in extra if normalise(skill) not in held]:
            save_settings(path, profile.model_copy(update={"skills": [*profile.skills, *new]}))
    save_settings(data_dir / VERSIONS, versions)


def follow_changes(data_dir: Path, before: Sequence[str], after: Sequence[str]) -> None:
    """Keep versions with a point that the user has rewritten, but have them checked again."""
    if len(before) != len(after):
        return
    versions = load_versions(data_dir)
    changed = {
        old: new
        for old, new in zip(before, after, strict=True)
        if old not in after and new not in before
    }
    entries = [entry for entry in versions.points if entry.point in changed]
    if not entries:
        return
    old_texts = {text for entry in entries for text in entry.texts().values()}
    versions.confirmed = [text for text in versions.confirmed if text not in old_texts]
    for entry in entries:
        entry.point = changed[entry.point]
    save_versions(data_dir, versions, confirm=False)
