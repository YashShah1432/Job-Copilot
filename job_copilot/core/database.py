"""SQLite connection, schema and transactions. Use one connection per thread."""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

DATABASE_NAME = "job_copilot.db"

# Each entry upgrades the database by one version. Never edit a released entry; append a new one.
MIGRATIONS = (
    """
    CREATE TABLE jobs (
      id INTEGER PRIMARY KEY,
      company TEXT NOT NULL, title TEXT NOT NULL, location TEXT NOT NULL,
      company_norm TEXT NOT NULL, title_norm TEXT NOT NULL, location_norm TEXT NOT NULL,
      work_mode TEXT, posted_at TEXT, deadline_at TEXT,
      jd_text TEXT, requirements_json TEXT,
      status TEXT NOT NULL, reason_code TEXT, reason_detail TEXT,
      filter_hash TEXT, notes TEXT,
      created_at TEXT NOT NULL, updated_at TEXT NOT NULL
    );
    CREATE INDEX idx_jobs_identity ON jobs(company_norm, title_norm, location_norm);
    CREATE INDEX idx_jobs_status ON jobs(status);

    CREATE TABLE job_sources (
      id INTEGER PRIMARY KEY,
      job_id INTEGER NOT NULL REFERENCES jobs(id),
      portal TEXT NOT NULL, ats_type TEXT, external_id TEXT,
      url TEXT NOT NULL,
      canonical_url TEXT NOT NULL UNIQUE,
      is_priority INTEGER NOT NULL DEFAULT 0,
      seen_at TEXT NOT NULL
    );
    CREATE INDEX idx_sources_job ON job_sources(job_id);
    CREATE UNIQUE INDEX idx_sources_external ON job_sources(portal, external_id)
      WHERE external_id IS NOT NULL;

    CREATE TABLE tailored_resumes (
      id INTEGER PRIMARY KEY,
      job_id INTEGER NOT NULL REFERENCES jobs(id),
      base_resume TEXT NOT NULL, content_json TEXT NOT NULL, pdf_path TEXT NOT NULL,
      model TEXT NOT NULL, created_at TEXT NOT NULL
    );

    CREATE TABLE qa_memory (
      id INTEGER PRIMARY KEY,
      question_norm TEXT NOT NULL, question TEXT NOT NULL, answer TEXT NOT NULL,
      company_norm TEXT NOT NULL DEFAULT '',
      source TEXT NOT NULL, times_used INTEGER NOT NULL DEFAULT 0, updated_at TEXT NOT NULL,
      UNIQUE (question_norm, company_norm)
    );

    CREATE TABLE job_events (
      id INTEGER PRIMARY KEY,
      job_id INTEGER NOT NULL REFERENCES jobs(id),
      status TEXT NOT NULL, detail TEXT, created_at TEXT NOT NULL
    );

    CREATE TABLE ai_usage (
      id INTEGER PRIMARY KEY,
      day TEXT NOT NULL,
      model TEXT NOT NULL,
      input_tokens INTEGER, output_tokens INTEGER,
      cost_micro_usd INTEGER NOT NULL,
      created_at TEXT NOT NULL
    );
    CREATE INDEX idx_ai_usage_day ON ai_usage(day);
    """,
    """
    CREATE TABLE searches (
      portal TEXT NOT NULL, title TEXT NOT NULL, searched_at TEXT NOT NULL,
      PRIMARY KEY (portal, title)
    );
    """,
    # Posting dates became times. The start of the day never makes a job look newer than it is.
    """
    UPDATE jobs SET posted_at = posted_at || 'T00:00:00+00:00' WHERE length(posted_at) = 10;
    """,
    # Without a job: an email that the user says is about something else.
    """
    CREATE TABLE replies (
      id INTEGER PRIMARY KEY,
      job_id INTEGER REFERENCES jobs(id),
      message_id TEXT NOT NULL UNIQUE,
      kind TEXT NOT NULL,
      sender TEXT NOT NULL, subject TEXT NOT NULL, received_at TEXT NOT NULL
    );
    CREATE INDEX idx_replies_job ON replies(job_id);

    CREATE TABLE follow_ups (
      job_id INTEGER PRIMARY KEY REFERENCES jobs(id),
      drafted INTEGER NOT NULL, decided_at TEXT NOT NULL
    );
    """,
    """
    CREATE TABLE documents (
      id INTEGER PRIMARY KEY,
      job_id INTEGER NOT NULL REFERENCES jobs(id),
      kind TEXT NOT NULL, content_json TEXT NOT NULL, created_at TEXT NOT NULL,
      UNIQUE (job_id, kind)
    );
    """,
    # Where the login for company sites was used.
    """
    CREATE TABLE site_accounts (
      site TEXT PRIMARY KEY,
      email TEXT NOT NULL,
      state TEXT NOT NULL,
      used_at TEXT NOT NULL
    );
    """,
    # Questions with the same meaning, so that a correction reaches all of them.
    """
    ALTER TABLE qa_memory ADD COLUMN meaning TEXT NOT NULL DEFAULT '';
    UPDATE qa_memory SET meaning = question_norm;
    """,
    # What the site says, such as "Full-time" or "Internship". The description can say otherwise.
    "ALTER TABLE jobs ADD COLUMN job_type TEXT;",
    # Which skills of jobs the user's own cover. Without `held`, none does.
    """
    CREATE TABLE skill_links (
      wanted TEXT PRIMARY KEY,
      shown TEXT NOT NULL,
      held TEXT NOT NULL,
      relation TEXT NOT NULL,
      checked_with TEXT NOT NULL,
      created_at TEXT NOT NULL
    );
    """,
)


def utc_text(moment: datetime | None = None) -> str:
    """UTC timestamp for storage. Defaults to now."""
    return (moment or datetime.now(UTC)).astimezone(UTC).isoformat(timespec="seconds")


@contextmanager
def transaction(conn: sqlite3.Connection) -> Iterator[None]:
    """Commit everything or nothing. An inner transaction joins the outer one."""
    if conn.in_transaction:
        yield
        return
    # IMMEDIATE takes the write lock first, so read-then-write steps cannot race.
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")


def open_database(path: Path) -> sqlite3.Connection:
    """Open the database, creating or upgrading it if needed."""
    conn = sqlite3.connect(path, timeout=10, autocommit=True)
    try:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA foreign_keys = ON")
        _migrate(conn)
    except BaseException:
        conn.close()
        raise
    return conn


def _migrate(conn: sqlite3.Connection) -> None:
    with transaction(conn):
        version: int = conn.execute("PRAGMA user_version").fetchone()[0]
        if version > len(MIGRATIONS):
            raise RuntimeError("This database was created by a newer version of JobCopilot.")
        for number, script in enumerate(MIGRATIONS[version:], start=version + 1):
            conn.executescript(script)
            conn.execute(f"PRAGMA user_version = {number}")
