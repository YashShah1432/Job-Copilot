"""Locations of bundled read-only files and writable user data."""

import os
from pathlib import Path

DATA_DIR_ENV = "JOB_COPILOT_DATA_DIR"


def get_bundle_dir() -> Path:
    """Folder with bundled files. The packaged program keeps them in the same places."""
    return Path(__file__).resolve().parents[1]


def get_user_data_dir() -> Path:
    """Folder for user data. Does not create it."""
    override = os.environ.get(DATA_DIR_ENV)
    if override:
        return Path(override).expanduser().resolve()
    return Path.home() / ".job-copilot"
