"""Cover letters and interview sheets: only facts of the resume, written once, never sent."""

import shutil
import sqlite3
from collections.abc import Callable, Iterator
from io import BytesIO
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import Page
from pypdf import PdfReader

from job_copilot import document_commands
from job_copilot.ai import interview_writer
from job_copilot.ai.groq_client import AiError, GroqClient
from job_copilot.ai.interview_writer import DraftQuestion, QuestionDraft, write_interview_sheet
from job_copilot.automation.assistant import fill_open_form
from job_copilot.automation.form_filler import fill_form
from job_copilot.compiler.latex import build_letter_pdf
from job_copilot.core.answers import AnswerBook
from job_copilot.core.documents import (
    CoverLetter,
    InterviewSheet,
    load_document,
    prove_skills,
    save_document,
)
from job_copilot.core.jobs import JobPosting
from job_copilot.core.requirements import AnyOfSkills, Requirements
from job_copilot.document_commands import LetterForForm, write_letter, write_sheet
from job_copilot.main import launch_app
from job_copilot.prepare_commands import Desk, open_desk
from tests.resume_data import RESUME
from tests.test_answers import CONTACT, PROFILE
from tests.world import World

NEEDS = Requirements(
    required_skills=[
        AnyOfSkills(any_of=["Python"]),
        AnyOfSkills(any_of=["Java", "Flask"]),
        AnyOfSkills(any_of=["SQL"]),
        AnyOfSkills(any_of=["Kubernetes"]),
    ]
)


class Ai:
    """Gives a prepared answer, or fails."""

    class settings:  # noqa: N801 - like the attribute of the real client
        tailor_model = "test-model"

    def __init__(self, answer: Any) -> None:
        self.answer = answer
        self.prompt = ""

    def ask(self, _: str, __: str, prompt: str, *___: object) -> Any:
        self.prompt = prompt
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


def test_every_required_skill_gets_its_proof_or_none() -> None:
    proofs = {proof.skill: proof.points for proof in prove_skills(NEEDS, RESUME)}
    assert proofs["Python"][0] == "Acme & Sons: Cleaned 10,000+ records using Python."
    assert "Finder: Built a search tool with Flask." in proofs["Python"]  # its technologies
    assert proofs["Java or Flask"] == ["Finder: Built a search tool with Flask."]
    assert "skills section" in proofs["SQL"][0]
    assert proofs["Kubernetes"] == []


def test_only_usable_questions_are_kept() -> None:
    asked = [
        DraftQuestion(question="1. How did you clean the records?", points=[0, 0, 99, -1]),
        DraftQuestion(question="How did you clean the records?", points=[1]),
        DraftQuestion(question="Tell me about Flask.", points=[3]),
        DraftQuestion(question="Did you see https://evil.example ?", points=[]),
        DraftQuestion(question="x" * 300 + "?", points=[]),
        *(DraftQuestion(question=f"What about part {n}?", points=[]) for n in range(20)),
    ]
    ai: Any = Ai(QuestionDraft(questions=asked))
    sheet = write_interview_sheet(ai, RESUME, "We need Python.", NEEDS, "AI Engineer")
    assert len(sheet.questions) == 8
    first = sheet.questions[0]
    assert first.question == "How did you clean the records?"
    assert first.points == ["Acme & Sons: Cleaned 10,000+ records using Python."]
    assert not any("evil" in item.question for item in sheet.questions)
    assert sheet.introduction == RESUME.summary
    assert CONTACT.phone not in ai.prompt


def test_without_the_ai_there_is_still_a_sheet() -> None:
    ai: Any = Ai(AiError("not available"))
    sheet = write_interview_sheet(ai, RESUME, "We need Python.", NEEDS, "AI Engineer")
    assert sheet.questions[0].question == "What have you built with Python?"
    assert sheet.to_ask == interview_writer.TO_ASK


@pytest.fixture
def desk(world: World, monkeypatch: pytest.MonkeyPatch) -> Iterator[Desk]:
    """One checked job, number 1."""
    monkeypatch.setattr(document_commands, "write_email", lambda *_: "Dear Hiring Team,\n\nHi.\n")
    with open_desk() as desk:
        link = "https://jobs.lever.co/acme/0c1d2e3f-1111-2222-3333-444455556666"
        job = desk.store.record(
            JobPosting(portal="lever", url=link, title="AI Engineer", company="Acme")
        )
        desk.store.keep_description(job.job_id, "We need Python.")
        yield desk


def test_a_letter_is_written_once_and_keeps_the_changes(
    desk: Desk, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert write_letter(desk, 1).text.startswith("Dear Hiring Team")
    save_document(desk.conn, 1, CoverLetter(text="Mine"))
    assert write_letter(desk, 1).text == "Mine"


def test_nothing_is_written_before_the_resume_is_confirmed(
    desk: Desk, monkeypatch: pytest.MonkeyPatch
) -> None:
    draft = RESUME.model_copy(deep=True)
    draft.experience[0].confirmed = False
    monkeypatch.setattr(document_commands, "load_resume", lambda _: draft)
    with pytest.raises(ValueError, match="confirm"):
        write_letter(desk, 1)
    with pytest.raises(ValueError, match="confirm"):
        write_sheet(desk, 1)


def test_a_job_that_was_never_read_gets_no_letter(desk: Desk) -> None:
    desk.conn.execute("UPDATE jobs SET jd_text = NULL")
    with pytest.raises(ValueError, match="not known yet"):
        write_letter(desk, 1)


def test_a_sheet_is_saved(desk: Desk, monkeypatch: pytest.MonkeyPatch) -> None:
    ai: Any = Ai(AiError("not available"))
    desk.client = ai
    made = write_sheet(desk, 1)
    assert load_document(desk.conn, 1, InterviewSheet) == made
    desk.conn.execute("UPDATE documents SET content_json = '{\"old\": 1}'")
    assert load_document(desk.conn, 1, InterviewSheet) is None


def test_both_are_shown_in_the_terminal(
    desk: Desk, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    link = desk.store.waiting(desk.verifier.filter_hash, None)[0]["url"]
    monkeypatch.setattr(document_commands, "build_letter_pdf", lambda *_: b"%PDF-1.4 letter")
    assert launch_app(["--letter", link]) == 0
    assert "Dear Hiring Team" in capsys.readouterr().out
    monkeypatch.setattr(GroqClient, "ask", Ai(AiError("not available")).ask)
    assert launch_app(["--interview", link]) == 0
    output = capsys.readouterr().out
    assert "What have you built with Python?\n  - " in output
    assert launch_app(["--letter", "https://jobs.example.com/9"]) == 1
    assert "not known yet" in capsys.readouterr().out


FORM = """
<form><label>Email<input name=e></label>
<label>Cover letter (optional)<textarea id=letter></textarea></label>
<label>Cover Letter<input type=file id=file></label>
<label>Anything else?<textarea id=other></textarea></label></form>
"""


def test_a_form_gets_the_letter_as_text_and_file(
    desk: Desk, site: Callable[..., Page], db: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(document_commands, "build_letter_pdf", lambda *_: b"%PDF-1.4 letter")
    page = site({"https://jobs.example.com/": FORM})
    book = AnswerBook(db, CONTACT, PROFILE)
    letter = LetterForForm(desk, 1)
    result = fill_form(page, book, "Acme", None, letter)
    assert page.locator("#letter").input_value().startswith("Dear Hiring Team")
    name = page.locator("#file").evaluate("el => el.files[0].name")
    assert name == "Asha_Rao_Cover_Letter.pdf"
    assert [field.question for field in result.left] == ["Anything else?"]


def test_the_resume_still_goes_into_the_step_after_the_letter(
    desk: Desk, site: Callable[..., Page], db: sqlite3.Connection, tmp_path: Path
) -> None:
    resume = tmp_path / "resume.pdf"
    resume.write_bytes(b"%PDF-1.4 resume")
    letter = LetterForForm(desk, 1)
    save_document(desk.conn, 1, CoverLetter(text="Dear team"))
    page = site(
        {
            "https://jobs.example.com/": """<div id=a>
            <label>Cover letter<input type=file id=letter></label>
            <button type=button onclick="a.remove(); b.hidden = false">Next</button></div>
            <div id=b hidden><label>Resume<input type=file id=resume></label></div>"""
        }
    )
    book = AnswerBook(db, CONTACT, PROFILE)
    fill_open_form(page.context, book, lambda *_: None, resume=resume, letter=letter)
    assert page.locator("#resume").evaluate("el => el.files[0]?.name") == "Asha_Rao_Resume.pdf"


def test_no_letter_is_written_for_a_form_without_that_question(
    desk: Desk, site: Callable[..., Page], db: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    page = site({"https://jobs.example.com/": "<form><label>Email<input></label></form>"})
    fill_form(page, AnswerBook(db, CONTACT, PROFILE), "Acme", None, LetterForForm(desk, 1))
    assert load_document(desk.conn, 1, CoverLetter) is None


def test_a_letter_that_cannot_be_written_leaves_the_field_to_the_user(
    desk: Desk, site: Callable[..., Page], db: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[int] = []

    def fail(*_: object) -> str:
        calls.append(1)
        raise AiError("not available")

    monkeypatch.setattr(document_commands, "write_email", fail)
    page = site({"https://jobs.example.com/": FORM})
    result = fill_form(page, AnswerBook(db, CONTACT, PROFILE), "Acme", None, LetterForForm(desk, 1))
    assert page.locator("#letter").input_value() == ""
    assert len(result.left) == 3
    assert len(calls) == 1


@pytest.mark.skipif(shutil.which("pdflatex") is None, reason="pdflatex not installed")
def test_a_letter_becomes_a_page() -> None:
    text = "Dear Hiring Team,\n\nI save 30% & more.\n\nRegards,\nAsha Rao\nasha_rao@example.com\n"
    pages = PdfReader(BytesIO(build_letter_pdf("Asha Rao", text))).pages
    assert len(pages) == 1
    shown = pages[0].extract_text()
    assert "I save 30% & more." in shown
    assert "asha_rao@example.com" in shown
