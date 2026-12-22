from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from job_copilot.main import launch_app
from job_copilot.ui.server import create_app


def test_health_slice(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    data_dir = tmp_path / "data"
    monkeypatch.setenv("JOB_COPILOT_DATA_DIR", str(data_dir))

    response = TestClient(create_app(), base_url="http://127.0.0.1").get("/api/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"

    assert launch_app(["--check"]) == 0
    assert str(data_dir) in capsys.readouterr().out

    # Checking must not create or change user data.
    assert not data_dir.exists()

    rebound = TestClient(create_app(), base_url="http://evil.example").get("/api/health")
    assert rebound.status_code == 400
