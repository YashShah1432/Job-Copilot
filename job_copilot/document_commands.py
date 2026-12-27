"""Cover letters and interview sheets for single jobs. All facts come from the confirmed resume."""

from collections.abc import Callable
from pathlib import Path

from job_copilot.ai.email_writer import write_email
from job_copilot.ai.groq_client import AiError
from job_copilot.ai.interview_writer import write_interview_sheet
from job_copilot.compiler.latex import LatexError, build_letter_pdf
from job_copilot.console import say
from job_copilot.core.budget import DailyBudgetReachedError
from job_copilot.core.database import DATABASE_NAME
from job_copilot.core.documents import (
    CoverLetter,
    InterviewSheet,
    load_document,
    save_document,
)
from job_copilot.core.paths import get_user_data_dir
from job_copilot.core.resume import Resume, load_resume
from job_copilot.prepare_commands import CONFIRM_FIRST, KNOWN_ERRORS, Desk, open_desk


def write_letter(desk: Desk, job_id: int) -> CoverLetter:
    """The saved letter of this job, or a new one."""
    if saved := load_document(desk.conn, job_id, CoverLetter):
        return saved
    resume, job = _resume_for(desk, job_id), desk.store.get(job_id)
    needs = desk.verifier.requirements(job_id)
    text = write_email(desk.client, resume, job["jd_text"], needs, job["title"], job["company"])
    letter = CoverLetter(text=text)
    save_document(desk.conn, job_id, letter)
    return letter


def write_sheet(desk: Desk, job_id: int) -> InterviewSheet:
    """A new interview sheet, which replaces an earlier one."""
    resume, job = _resume_for(desk, job_id), desk.store.get(job_id)
    needs = desk.verifier.requirements(job_id)
    sheet = write_interview_sheet(desk.client, resume, job["jd_text"], needs, job["title"])
    save_document(desk.conn, job_id, sheet)
    return sheet


def _resume_for(desk: Desk, job_id: int) -> Resume:
    """What the company gets to see: the resume made for the job, or else the user's own."""
    if not desk.store.get(job_id)["jd_text"]:
        raise ValueError("The description of this job is not known yet. Open the job first.")
    if load_resume(desk.data_dir).unconfirmed:
        raise ValueError(CONFIRM_FIRST)
    prepared = desk.prepared_resume(job_id)
    return prepared[0] if prepared else load_resume(desk.data_dir)


def show_letter(link: str) -> int:
    """`--letter`: the cover letter for a job that JobCopilot knows."""

    def show(desk: Desk, job_id: int) -> None:
        letter = write_letter(desk, job_id)
        say(f"\n{letter.text}")
        say(f"As a page: {save_letter_pdf(desk.data_dir, job_id, letter.text)}")

    return _for_job(link, show)


def show_sheet(link: str) -> int:
    """`--interview`: what to prepare for the interview, for a job that JobCopilot knows."""

    def show(desk: Desk, job_id: int) -> None:
        sheet = write_sheet(desk, job_id)
        say(f"\nTELL ME ABOUT YOURSELF\n{sheet.introduction}\n\nQUESTIONS THEY MAY ASK")
        for item in sheet.questions:
            say("\n".join([item.question, *(f"  - {point}" for point in item.points)]))
        say("\nWHAT THEY ASK FOR, AND YOUR PROOF")
        for proof in sheet.skills:
            points = proof.points or ["not in your resume"]
            say("\n".join([proof.skill, *(f"  - {point}" for point in points)]))
        say("\n".join(["\nQUESTIONS YOU CAN ASK", *sheet.to_ask]))

    return _for_job(link, show)


def _for_job(link: str, work: Callable[[Desk, int], None]) -> int:
    if not (get_user_data_dir() / DATABASE_NAME).exists():
        say("No database yet. Run: job-copilot --init")
        return 1
    try:
        with open_desk() as desk:
            job_id = desk.store.find(link)
            if job_id is None:
                say(f"This job is not known yet. Run: job-copilot --apply {link}")
                return 1
            work(desk, job_id)
            say(f"\nAI cost: ${desk.budget.spent_here():.5f}")
    except KNOWN_ERRORS as error:
        say(error)
        return 1
    return 0


class LetterForForm:
    """Writes the letter only once a form asks for it. Without one, the field is left empty."""

    def __init__(self, desk: Desk, job_id: int) -> None:
        self._desk, self._job_id = desk, job_id
        self._is_tried = False
        self._letter: CoverLetter | None = None

    def text(self) -> str | None:
        if not self._is_tried:
            self._is_tried = True
            try:
                self._letter = write_letter(self._desk, self._job_id)
                say("The form asks for a cover letter. Read the one that was filled in.")
            except (AiError, DailyBudgetReachedError, ValueError) as error:
                say(f"No cover letter was written. {error}")
        return self._letter.text if self._letter else None

    def pdf(self) -> Path | None:
        text = self.text()
        try:
            return save_letter_pdf(self._desk.data_dir, self._job_id, text) if text else None
        except (LatexError, OSError) as error:
            say(f"The cover letter could not be made into a PDF. {error}")
            return None


def save_letter_pdf(data_dir: Path, job_id: int, text: str) -> Path:
    folder = data_dir / "cover_letters"
    folder.mkdir(exist_ok=True)
    path = folder / f"Letter_{job_id}.pdf"
    path.write_bytes(build_letter_pdf(load_resume(data_dir).contact.name, text))
    return path
