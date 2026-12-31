import sqlite3
from pathlib import Path

import pytest

from job_copilot.core import database
from job_copilot.core.database import open_database, transaction
from job_copilot.core.jobs import JobStore


def test_reopening_keeps_data(db_path: Path) -> None:
    conn = open_database(db_path)
    conn.execute("INSERT INTO qa_memory VALUES (1, 'q', 'Q', 'A', '', 'user', 0, 'now', 'q')")
    conn.close()
    conn = open_database(db_path)
    assert conn.execute("SELECT answer FROM qa_memory").fetchone()["answer"] == "A"
    conn.close()


def test_failed_transaction_rolls_back_everything(db: sqlite3.Connection) -> None:
    with pytest.raises(RuntimeError), transaction(db), transaction(db):
        db.execute("INSERT INTO qa_memory VALUES (1, 'q', 'Q', 'A', '', 'user', 0, 'now', 'q')")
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


def test_an_older_database_is_brought_up_to_date(
    db_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with monkeypatch.context() as older:
        older.setattr(database, "MIGRATIONS", database.MIGRATIONS[:2])
        conn = open_database(db_path)
    conn.execute(
        "INSERT INTO jobs (company, title, location, company_norm, title_norm, location_norm,"
        " posted_at, status, created_at, updated_at)"
        " VALUES ('Acme', 'Engineer', '', 'acme', 'engineer', '', '2026-12-23', 'DISCOVERED',"
        " 'now', 'now')"
    )
    conn.close()
    conn = open_database(db_path)
    job_id = conn.execute("SELECT id FROM jobs").fetchone()[0]
    assert JobStore(conn).get(job_id)["job_type"] is None
    assert JobStore(conn).get(job_id)["posted_at"] == "2026-12-23T00:00:00+00:00"
    assert conn.execute("SELECT count(*) FROM replies").fetchone()[0] == 0
    conn.close()


def test_older_answers_stand_for_themselves(db_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with monkeypatch.context() as older:
        older.setattr(database, "MIGRATIONS", database.MIGRATIONS[:6])
        conn = open_database(db_path)
    conn.execute(
        "INSERT INTO qa_memory VALUES (1, 'shifts', 'Shifts?', 'Any', '', 'user', 0, 'now')"
    )
    conn.close()
    conn = open_database(db_path)
    assert conn.execute("SELECT answer, meaning FROM qa_memory").fetchone()[:] == ("Any", "shifts")
    conn.close()
