import json
from pathlib import Path

import httpx2
import pytest

from job_copilot import commands, main
from job_copilot.compiler.latex import ResumePdf
from job_copilot.core.requirements import Experience, Requirements
from job_copilot.core.resume import BASE_RESUME, Resume
from job_copilot.core.settings import Profile, save_settings
from tests.resume_data import RESUME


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


def save_resume(data_dir: Path, *, confirmed: bool) -> None:
    job = RESUME.experience[0].model_copy(update={"confirmed": confirmed})
    path = data_dir / BASE_RESUME
    path.parent.mkdir(exist_ok=True)
    resume = RESUME.model_copy(update={"experience": [job]})
    path.write_text(resume.model_dump_json(), encoding="utf-8")


def test_tailor_makes_a_resume_only_for_suitable_jobs(
    jd_file: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    needs = Requirements(experience=Experience(min_years=3, quote="3+ years of experience"))
    draft = {
        "kind": "other",
        "builds": [0],
        "tools": ["Python"],
        "closing": 0,
        "experience": [],
        "projects": [{"entry": 1, "points": []}],
        "skills": [],
    }

    def reply(request: httpx2.Request) -> httpx2.Response:
        # The stronger model tailors; the cheap one reads the JD.
        tailoring = b"gpt-oss-120b" in request.content
        # The title helps to tell which kind of job it is.
        assert tailoring == (
            b"Dev / Ops" in request.content and b"0: dashboards" in request.content
        )
        content = json.dumps(draft) if tailoring else needs.model_dump_json()
        usage = {"prompt_tokens": 1000, "completion_tokens": 500}
        return httpx2.Response(
            200, json={"choices": [{"message": {"content": content}}], "usage": usage}
        )

    built: list[tuple[Resume, bool]] = []

    def build(resume: Resume, *, show_city: bool) -> ResumePdf:
        built.append((resume, show_city))
        return ResumePdf(b"%PDF", ["Old point"])

    real_client = httpx2.Client
    monkeypatch.setattr(
        httpx2, "Client", lambda **options: real_client(transport=httpx2.MockTransport(reply))
    )
    monkeypatch.setattr(commands, "build_one_page_pdf", build)
    monkeypatch.setenv("GROQ_API_KEY", "test-key-not-real")
    data_dir = jd_file.parent / "data"
    main.launch_app(["--init"])
    save_resume(data_dir, confirmed=False)
    command = ["--tailor", str(jd_file), "--title", "Dev / Ops", "--location", "Delhi"]

    save_settings(data_dir / "profile.json", Profile(years_experience=1))
    assert main.launch_app(command) == 0
    assert built == []

    save_settings(data_dir / "profile.json", Profile(years_experience=4))
    assert main.launch_app(command) == 0
    resume, show_city = built[0]
    assert resume.summary == f"{RESUME.summary} Builds dashboards using Python."
    assert resume.projects[0].name == "Chatter"
    assert show_city is False
    output = capsys.readouterr().out
    assert "left out to fit: Old point" in output
    assert "confirm the points for Acme & Sons" in output
    assert [p.name.startswith("DRAFT_Resume_Dev-Ops_") for p in data_dir.rglob("*.pdf")] == [True]

    save_resume(data_dir, confirmed=True)
    assert main.launch_app(["--resume"]) == 0
    assert len(list(data_dir.rglob("Resume_General_*.pdf"))) == 1


def test_resume_command_needs_a_base_resume(
    jd_file: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main.launch_app(["--resume"]) == 1
    assert "No base resume" in capsys.readouterr().out
