"""Import `applications.json` from before the database existed. The file is only read."""

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from job_copilot.core.database import transaction
from job_copilot.core.job_url import identify_site
from job_copilot.core.jobs import JobPosting, JobStatus, JobStore

_STATUSES = {
    "APPLIED": JobStatus.APPLIED,
    "SKIPPED_DUPLICATE": JobStatus.SKIPPED_BY_USER,
    "SKIPPED_BLACKLIST": JobStatus.SKIPPED_FILTER,
    "SKIPPED_FILTER_MISMATCH": JobStatus.SKIPPED_FILTER,
    "PAUSED_USER_SKIPPED": JobStatus.SKIPPED_BY_USER,
    "PAUSED_FOR_USER_REVIEW": JobStatus.AWAITING_REVIEW,
}


@dataclass
class ImportResult:
    imported: int = 0
    already_known: int = 0
    unreadable: int = 0


def import_ledger(conn: sqlite3.Connection, path: Path) -> ImportResult:
    """Import every entry not already known. Safe to run again."""
    result = ImportResult()
    if not path.exists():
        return result
    store = JobStore(conn)
    entries = json.loads(path.read_text(encoding="utf-8-sig"))
    with transaction(conn):
        for entry in entries:
            try:
                posting = JobPosting(
                    portal=identify_site(entry["url"]),
                    url=entry["url"],
                    external_id=entry.get("job_id") or None,
                    company=entry.get("company") or "",
                    title=entry.get("title") or "",
                )
                seen_at = datetime.fromisoformat(entry["timestamp"])
            except (KeyError, TypeError, ValueError, AttributeError):
                result.unreadable += 1
                continue
            # Anything unrecognised becomes FAILED, which waits for the user.
            status = _STATUSES.get(entry.get("status"), JobStatus.FAILED)
            if store.record(posting, status, seen_at).is_new:
                result.imported += 1
            else:
                result.already_known += 1
    return result
