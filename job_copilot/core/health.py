"""Environment checks shared by `--check` and the health endpoint. Read-only."""

import os
import shutil
from importlib.util import find_spec
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from job_copilot import __version__
from job_copilot.core.paths import get_bundle_dir, get_user_data_dir


class Check(BaseModel):
    name: str
    ok: bool
    required: bool
    detail: str


class HealthReport(BaseModel):
    status: Literal["ok", "error"]
    version: str
    checks: list[Check]


def _can_write(path: Path) -> bool:
    """Whether `path` is a writable folder, or could be created as one."""
    while not path.exists() and path != path.parent:
        path = path.parent
    return path.is_dir() and os.access(path, os.W_OK)


def run_health_checks() -> HealthReport:
    data_dir = get_user_data_dir()
    writable = _can_write(data_dir)
    templates = (get_bundle_dir() / "templates").is_dir()
    env_file = (data_dir / ".env").is_file()
    compiler = next((c for c in ("pdflatex", "tectonic") if shutil.which(c)), None)
    playwright = find_spec("playwright") is not None

    checks = [
        Check(
            name="data_dir",
            ok=writable,
            required=True,
            detail="writable" if writable else "not writable",
        ),
        Check(
            name="templates",
            ok=templates,
            required=True,
            detail="found" if templates else "missing",
        ),
        Check(
            name="env_file",
            ok=env_file,
            required=False,
            detail="found" if env_file else "missing; see .env.example",
        ),
        Check(
            name="latex",
            ok=compiler is not None,
            required=False,
            detail=compiler or "install pdflatex or tectonic",
        ),
        Check(
            name="playwright",
            ok=playwright,
            required=False,
            detail="installed" if playwright else "not installed",
        ),
    ]
    healthy = all(check.ok for check in checks if check.required)
    return HealthReport(status="ok" if healthy else "error", version=__version__, checks=checks)
