from pathlib import Path

import httpx2
import pytest

from job_copilot import main
from job_copilot.core.requirements import Experience, Requirements
from job_copilot.core.settings import Profile, save_settings


@pytest.fixture
def jd_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("JOB_COPILOT_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    path = tmp_path / "jd.txt"
    path.write_text("Requires 3+ years of experience → Python", encoding="utf-8")
    return path


def test_verify_prints_the_decision_and_cost(
    jd_file: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    needs = Requirements(experience=Experience(min_years=3, quote="3+ years of experience"))
    reply = {
        "choices": [{"message": {"content": needs.model_dump_json()}}],
        "usage": {"prompt_tokens": 1000, "completion_tokens": 500},
    }
    fake = httpx2.Client(
        transport=httpx2.MockTransport(lambda request: httpx2.Response(200, json=reply))
    )
    main.launch_app(["--init"])
    save_settings(jd_file.parent / "data" / "profile.json", Profile(years_experience=1))
    monkeypatch.setenv("GROQ_API_KEY", "test-key-not-real")
    monkeypatch.setattr(httpx2, "Client", lambda **options: fake)

    assert main.launch_app(["--verify", str(jd_file), "--title", "Software Engineer"]) == 0
    output = capsys.readouterr().out
    assert "  experience: 3+ years of experience" in output
    assert "  required skills: not stated" in output
    assert "SKIP: EXPERIENCE_MISMATCH" in output
    assert "you have 1" in output
    assert "AI cost: $0.00035" in output


def test_verify_explains_what_is_missing(jd_file: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main.launch_app(["--verify", str(jd_file)]) == 1
    assert "--init" in capsys.readouterr().out
    main.launch_app(["--init"])
    assert main.launch_app(["--verify", str(jd_file)]) == 1
    assert "GROQ_API_KEY is missing" in capsys.readouterr().out
    assert main.launch_app(["--verify", str(jd_file.parent / "none.txt")]) == 1
    assert "none.txt" in capsys.readouterr().out
