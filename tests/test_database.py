import sqlite3
from pathlib import Path

import pytest

from job_copilot.core.database import open_database, transaction


def test_reopening_keeps_data(db_path: Path) -> None:
    conn = open_database(db_path)
    conn.execute("INSERT INTO qa_memory VALUES (1, 'q', 'Q', 'A', '', 'user', 0, 'now')")
    conn.close()
    conn = open_database(db_path)
    assert conn.execute("SELECT answer FROM qa_memory").fetchone()["answer"] == "A"
    conn.close()


def test_failed_transaction_rolls_back_everything(db: sqlite3.Connection) -> None:
    with pytest.raises(RuntimeError), transaction(db), transaction(db):
        db.execute("INSERT INTO qa_memory VALUES (1, 'q', 'Q', 'A', '', 'user', 0, 'now')")
        raise RuntimeError
    assert db.execute("SELECT COUNT(*) FROM qa_memory").fetchone()[0] == 0


def test_foreign_keys_are_enforced(db: sqlite3.Connection) -> None:
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("INSERT INTO job_events VALUES (1, 99, 'READY', NULL, 'now')")


def test_refuses_a_database_from_a_newer_version(db_path: Path) -> None:
    conn = open_database(db_path)
    conn.execute("PRAGMA user_version = 999")
    conn.close()
    with pytest.raises(RuntimeError, match="newer version"):
        open_database(db_path)
