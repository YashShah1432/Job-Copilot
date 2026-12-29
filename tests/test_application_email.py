import imaplib
import webbrowser
from collections.abc import Sequence
from email.message import EmailMessage
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Self, cast

import pytest

from job_copilot import commands
from job_copilot.ai.email_writer import EmailDraft, write_email
from job_copilot.ai.groq_client import AiError, GroqClient
from job_copilot.core.application_email import (
    GMAIL_FILE,
    EmailError,
    GmailAccount,
    build_email,
    find_application_email,
    load_gmail_account,
    save_gmail_draft,
)
from job_copilot.core.requirements import AnyOfSkills, Requirements
from job_copilot.main import launch_app
from tests.resume_data import RESUME
from tests.test_vault import windows_only


@pytest.mark.parametrize(
    ("text", "address"),
    [
        ("Interested? Share your CV at talent@acme.co.in.", "talent@acme.co.in"),
        ("How to apply:\nEmail hr@acme.com with the subject AI Engineer", "hr@acme.com"),
        ("Send your resume to\njobs+ai@acme.com", "jobs+ai@acme.com"),
        ("careers@acme.com", "careers@acme.com"),
        ("Press: press@acme.com. To apply, write to join@acme.com", "join@acme.com"),
        ("If you need an accommodation to apply, contact help@acme.com.", None),
        ("Report recruitment fraud to security@acme.com", None),
        ("We never ask for money. Questions? info@acme.com", None),
        ("Apply on our website", None),
        (
            "Hiring in India: hr@acme.com. This inbox does not process resume submissions.",
            None,
        ),
        ("Careers: hr@acme.com. Applications must be made through posted job openings", None),
        ("Careers: hr@acme.com. Applications must be submitted via email", "hr@acme.com"),
    ],
)
def test_only_addresses_meant_for_applications_are_found(text: str, address: str | None) -> None:
    assert find_application_email(text) == address


def an_email() -> EmailMessage:
    return build_email(
        sender="asha@example.com",
        name="Asha Rao",
        to="hr@acme.com",
        subject="Application\r\nBcc: other@example.com",
        body="Hello",
        resume=b"%PDF",
        file_name="Resume.pdf",
    )


def test_a_job_title_cannot_add_email_headers() -> None:
    assert an_email()["Bcc"] is None


class FakeGmail:
    """Records what is stored. Has no way to send."""

    stored: list[tuple[str, str]] = []
    refuse = False

    def __init__(self, *_: object, **__: object) -> None: ...
    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None: ...
    def login(self, _: str, password: str) -> None:
        if self.refuse:
            raise imaplib.IMAP4.error(f"bad password {password}")

    def list(self) -> tuple[str, Sequence[bytes]]:
        return "OK", [
            b'(\\HasNoChildren) "/" "INBOX"',
            b'(\\Drafts \\HasNoChildren) "/" "[Gmail]/Entw&APw-rfe"',
        ]

    def append(self, folder: str, flags: str, *_: object) -> tuple[str, Sequence[bytes]]:
        self.stored.append((folder, flags))
        return "OK", []


def test_a_draft_goes_to_the_drafts_folder_in_any_language(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(imaplib, "IMAP4_SSL", FakeGmail)
    monkeypatch.setattr(FakeGmail, "stored", [])
    save_gmail_draft(GmailAccount("asha@example.com", "secret"), an_email())
    assert FakeGmail.stored == [('"[Gmail]/Entw&APw-rfe"', r"(\Draft)")]


def test_a_refused_draft_does_not_show_the_password(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(imaplib, "IMAP4_SSL", FakeGmail)
    monkeypatch.setattr(FakeGmail, "refuse", True)
    with pytest.raises(EmailError) as caught:
        save_gmail_draft(GmailAccount("asha@example.com", "secret"), an_email())
    assert "secret" not in str(caught.value)


def written(answer: list[str] | None) -> str:
    def ask(*_: Any) -> EmailDraft:
        if answer is None:
            raise AiError("no answer")
        return EmailDraft(paragraphs=answer)

    client = cast(GroqClient, SimpleNamespace(ask=ask, settings=SimpleNamespace(tailor_model="m")))
    needs = Requirements(required_skills=[AnyOfSkills(any_of=["kubernetes"])])
    return write_email(client, RESUME, "JD", needs, "Senior Kubernetes Engineer", "Globex")


def test_a_true_email_is_used_and_signed() -> None:
    text = written(["I cleaned records using Python. I'd like to do this at Globex."])
    assert text.startswith("Dear Hiring Team,\n\nI am applying for the Senior Kubernetes Engineer")
    assert "I cleaned records using Python." in text
    assert "Asha Rao\n5550100\nasha@example.com" in text


def test_a_number_may_only_become_more_modest() -> None:
    assert "I cleaned 10,000 records." in written(["I cleaned 10,000 records."])
    for more in ("5+", "5%"):
        assert RESUME.summary in written([f"I built {more} dashboards."])


def test_an_exaggerating_word_is_dropped() -> None:
    assert "Built Finder with testing." in written(["Built Finder with extensive testing."])

    assert "Wrote a big set of tests." in written(["Wrote an extensive big set of tests."])


@pytest.mark.parametrize(
    ("answer", "is_used"),
    [
        ("At Acme & Sons I cleaned records using Python.", True),
        ("At Acme I built dashboards in Power BI. In my project Finder I used Flask.", True),
        ("At Acme I cleaned records with Flask.", False),
        ("I was an intern at Acme. I also used LangChain there.", False),
        ("I built Finder with Flask and LangChain.", False),
        ("I built Finder and Chatter with Flask and LangChain.", True),
        ("I use Python, Flask and LangChain.", True),
    ],
)
def test_a_skill_is_only_used_where_the_resume_shows_it(answer: str, is_used: bool) -> None:
    assert (answer in written([answer])) is is_used


def test_the_ai_gets_one_more_try_and_hears_what_was_wrong() -> None:
    answers = [["I worked at Google with kubernetes."], ["I cleaned records using Python."]]
    asked: list[str] = []

    def ask(_: str, __: str, request: str, *___: object) -> EmailDraft:
        asked.append(request)
        return EmailDraft(paragraphs=answers[len(asked) - 1])

    client = cast(GroqClient, SimpleNamespace(ask=ask, settings=SimpleNamespace(tailor_model="m")))
    needs = Requirements(required_skills=[AnyOfSkills(any_of=["kubernetes"])])
    text = write_email(client, RESUME, "JD", needs, "Engineer", "Globex")
    assert "I cleaned records using Python." in text
    assert "refused" not in asked[0]
    assert "the resume does not say google, kubernetes" in asked[1]
    assert len(asked) == 2


@pytest.mark.parametrize(
    "answer",
    [
        None,
        [],
        ["I use kubernetes every day."],
        ["I have senior experience."],
        ["I cleaned 90,000 records."],
        ["I worked at Google."],
    ],
)
def test_an_email_that_claims_too_much_is_replaced(answer: list[str] | None) -> None:
    text = written(answer)
    assert RESUME.summary in text
    assert "Finder: Built a search tool with Flask." in text
    assert not answer or answer[0] not in text


@pytest.fixture
def data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("JOB_COPILOT_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("GMAIL_APP_PASSWORD", raising=False)
    monkeypatch.setattr(imaplib, "IMAP4_SSL", FakeGmail)
    monkeypatch.setattr(webbrowser, "open", lambda _: True)
    (tmp_path / "base_resumes").mkdir()
    (tmp_path / "base_resumes" / "main.json").write_text(RESUME.model_dump_json(), encoding="utf-8")
    return tmp_path


@windows_only
@pytest.mark.parametrize("typed", ["abcd efgh ijkl mnop", "GMAIL_APP_PASSWORD=abcdefghijklmnop"])
def test_the_gmail_password_is_tested_and_saved_encrypted(
    data_dir: Path, monkeypatch: pytest.MonkeyPatch, typed: str
) -> None:
    monkeypatch.setattr(commands, "getpass", lambda _: typed)
    assert launch_app(["--gmail"]) == 0
    assert b"abcdefghijklmnop" not in (data_dir / GMAIL_FILE).read_bytes()
    account = load_gmail_account(data_dir, "asha@example.com")
    assert account == GmailAccount("asha@example.com", "abcdefghijklmnop")


@pytest.mark.parametrize(("typed", "refuse"), [("my real password", False), ("a" * 16, True)])
def test_a_wrong_gmail_password_is_not_saved_or_shown(
    data_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    typed: str,
    refuse: bool,
) -> None:
    monkeypatch.setattr(commands, "getpass", lambda _: typed)
    monkeypatch.setattr(FakeGmail, "refuse", refuse)
    assert launch_app(["--gmail"]) == 1
    assert not (data_dir / GMAIL_FILE).exists()
    assert typed not in capsys.readouterr().out
