"""Read jobs for the dashboard and the CSV export."""

import csv
import io
import json
import sqlite3
from collections.abc import Sequence
from typing import Any

from job_copilot.core.documents import CoverLetter, InterviewSheet, load_document
from job_copilot.core.job_types import as_text, job_types
from job_copilot.core.jobs import JobStatus
from job_copilot.core.replies import ReplyStore

PAGE_SIZE = 50
VIEWS: dict[str, tuple[JobStatus, ...]] = {
    "review": (JobStatus.AWAITING_REVIEW,),
    "applied": (JobStatus.APPLIED,),
    "skipped": (JobStatus.SKIPPED_FILTER, JobStatus.SKIPPED_BY_USER),
    "failed": (JobStatus.FAILED,),
    "all": tuple(JobStatus),
}
_COLUMNS = (
    "id, company, title, location, work_mode, posted_at, status, reason_code, reason_detail,"
    " updated_at, job_type, jd_text"
)


def list_jobs(
    conn: sqlite3.Connection,
    statuses: Sequence[JobStatus],
    text: str = "",
    page: int = 1,
    page_size: int = PAGE_SIZE,
    only: list[int] | None = None,
) -> dict[str, Any]:
    """One page of jobs with the portals and link of each: newest first, or the IDs in `only`."""
    words = f"%{_escape_like(text.strip())}%"
    condition = (
        f"status IN ({', '.join('?' * len(statuses))})"
        " AND (company || char(10) || title || char(10) || location) LIKE ? ESCAPE '\\'"
    )
    values: tuple[str, ...] = (*statuses, words)
    order = "updated_at DESC, id DESC"
    if only is not None:
        condition += " AND id IN (SELECT value FROM json_each(?))"
        values += (json.dumps(only),)
        order = "(SELECT key FROM json_each(?) WHERE value = id)"
    total = conn.execute(f"SELECT count(*) FROM jobs WHERE {condition}", values).fetchone()[0]  # noqa: S608 - fixed text
    rows = conn.execute(
        f"SELECT {_COLUMNS} FROM jobs WHERE {condition}"  # noqa: S608 - fixed text
        f" ORDER BY {order} LIMIT ? OFFSET ?",
        (*values, *values[len(statuses) + 1 :], page_size, (page - 1) * page_size),
    ).fetchall()
    replies = ReplyStore(conn)
    jobs = [
        dict(row)
        | _sources(conn, row["id"])
        | {"standing": replies.standing(row["id"]), "job_type": _type(row)}
        for row in rows
    ]
    jobs = [{name: value for name, value in job.items() if name != "jd_text"} for job in jobs]
    return {"total": total, "pages": max(1, -(-total // page_size)), "jobs": jobs}


def job_details(conn: sqlite3.Connection, job_id: int) -> dict[str, Any]:
    """Everything known about one job. Raises KeyError if there is no such job."""
    row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
    if row is None:
        raise KeyError(job_id)
    job = dict(row) | _sources(conn, job_id) | {"job_type": _type(row)}
    job["requirements"] = json.loads(job.pop("requirements_json") or "null")
    job["notes"] = (job["notes"] or "").splitlines()
    job["resumes"] = _all(
        conn,
        "SELECT id, created_at FROM tailored_resumes WHERE job_id = ? ORDER BY id DESC",
        job_id,
    )
    replies = ReplyStore(conn)
    job["replies"], job["standing"] = replies.of_job(job_id), replies.standing(job_id)
    job["letter"] = load_document(conn, job_id, CoverLetter)
    job["interview"] = load_document(conn, job_id, InterviewSheet)
    job["events"] = _all(
        conn,
        "SELECT status, detail, created_at FROM job_events WHERE job_id = ? ORDER BY id",
        job_id,
    )
    return job


def export_csv(conn: sqlite3.Connection) -> str:
    fields = [
        "company",
        "title",
        "location",
        "job_type",
        "status",
        "standing",
        "reason_code",
        "posted_at",
        "updated_at",
    ]
    fields += ["portals", "url"]
    text = io.StringIO()
    writer = csv.DictWriter(text, fields, extrasaction="ignore")
    writer.writeheader()
    for job in list_jobs(conn, VIEWS["all"], page_size=1_000_000)["jobs"]:
        job["portals"] = ", ".join(job["portals"])
        writer.writerow({field: _safe_cell(job[field]) for field in fields})
    return text.getvalue()


def _type(row: sqlite3.Row) -> str:
    return as_text(job_types(row["title"], row["job_type"], row["jd_text"] or ""))


def _safe_cell(value: object) -> str:
    """Spreadsheets run cells that start like a formula, and job titles come from strangers."""
    text = str(value or "")
    return f"'{text}" if text.startswith(("=", "+", "-", "@", "\t", "\r")) else text


def _escape_like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _sources(conn: sqlite3.Connection, job_id: int) -> dict[str, Any]:
    rows = _all(conn, "SELECT portal, url FROM job_sources WHERE job_id = ? ORDER BY id", job_id)
    return {
        "portals": list(dict.fromkeys(row["portal"] for row in rows)),
        "url": rows[0]["url"] if rows else None,
    }


def _all(conn: sqlite3.Connection, query: str, job_id: int) -> list[dict[str, Any]]:
    return [dict(row) for row in conn.execute(query, (job_id,))]
