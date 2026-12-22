import json
from pathlib import Path
from typing import Any

import pytest

from job_copilot.core.database import open_database
from job_copilot.main import launch_app


def entry(url: str, status: str = "FAILED") -> dict[str, Any]:
    return {
        "job_id": "",
        "url": url,
        "platform": "linkedin",
        "company": "",
        "title": "",
        "status": status,
        "tailored_resume_path": "",
        "timestamp": "2026-12-02T19:11:14.656700+00:00",
    }


@pytest.fixture
def data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "data"
    monkeypatch.setenv("JOB_COPILOT_DATA_DIR", str(path))
    return path


def test_init_imports_once_and_never_changes_originals(
    data_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    data_dir.mkdir()
    ledger = data_dir / "applications.json"
    entries = [
        entry("https://www.linkedin.com/jobs/view/a-at-b-1"),
        entry("https://in.linkedin.com/jobs/view/1"),
        entry("https://www.linkedin.com/jobs/view/2", "APPLIED"),
        entry("https://www.linkedin.com/jobs/view/3", "SOMETHING_ELSE"),
        entry(""),
    ]
    ledger.write_text(json.dumps(entries), encoding="utf-8")
    config = data_dir / "config.json"
    config.write_text('{"job_titles": ["Mine"]}', encoding="utf-8")
    before = (ledger.read_bytes(), config.read_bytes())

    assert launch_app(["--init"]) == 0
    assert "3 imported, 1 already known, 1 unreadable" in capsys.readouterr().out
    assert launch_app(["--init"]) == 0
    assert "0 imported, 4 already known, 1 unreadable" in capsys.readouterr().out
    assert (ledger.read_bytes(), config.read_bytes()) == before

    conn = open_database(data_dir / "job_copilot.db")
    rows = [tuple(r) for r in conn.execute("SELECT status, created_at FROM jobs ORDER BY id")]
    conn.close()
    when = "2026-12-02T19:11:14+00:00"
    assert rows == [("FAILED", when), ("APPLIED", when), ("FAILED", when)]


def test_init_on_a_new_computer_and_status(
    data_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert launch_app(["--status"]) == 1
    assert not data_dir.exists()
    assert launch_app(["--init"]) == 0
    assert json.loads((data_dir / "profile.json").read_text("utf-8"))["years_experience"] is None
    assert (data_dir / "config.json").exists()
    capsys.readouterr()
    assert launch_app(["--status"]) == 0
    assert "AI spend today: $0.0000 of $1.00" in capsys.readouterr().out


def test_status_says_when_the_limit_is_reached(
    data_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    data_dir.mkdir()
    (data_dir / "config.json").write_text('{"daily_ai_budget_usd": 0}', encoding="utf-8")
    launch_app(["--init"])
    launch_app(["--status"])
    assert "DAILY LIMIT REACHED" in capsys.readouterr().out
