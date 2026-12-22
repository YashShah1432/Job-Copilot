import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

from job_copilot.core.database import open_database


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    return tmp_path / "job_copilot.db"


@pytest.fixture
def db(db_path: Path) -> Iterator[sqlite3.Connection]:
    conn = open_database(db_path)
    yield conn
    conn.close()
