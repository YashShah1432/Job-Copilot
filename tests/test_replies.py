"""What companies answer: understood by fixed rules, matched to the right job, never changed."""

import sqlite3
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from job_copilot.core.jobs import JobPosting, JobStatus, JobStore
from job_copilot.core.mailbox import Mail, read_mail
from job_copilot.core.replies import (
    ReplyKind,
    ReplyStore,
    classify,
    confirms,
    names_company,
    standing,
)

NOW = datetime.now(UTC)


def mail(text: str, subject: str = "Your application at Acme", **changes: Any) -> Mail:
    values: dict[str, Any] = {
        "message_id": f"<{abs(hash((text, subject)))}@mail>",
        "sender_name": "Acme Careers",
        "sender_address": "careers@acme.com",
        "subject": subject,
        "text": text,
        "received_at": NOW,
    }
    return Mail(**(values | changes))


@pytest.mark.parametrize(
    ("kind", "text"),
    [
        (
            "RECEIVED",
            "Hi Asha,\n\nThank you for applying to the AI Engineer role at Acme. Our team will\n"
            "review your application. If your profile matches, we will invite you to an interview.",
        ),
        (
            "RECEIVED",
            "We have received your application. Due to many applicants we may not be able to\n"
            "reply to everyone. Shortlisted candidates will be asked to take an online test.",
        ),
        (
            "RECEIVED",
            "Thanks for your interest in joining Acme! What happens next? Our hiring process has\n"
            "three steps: a coding test, a technical interview and a final call.",
        ),
        (
            "RECEIVED",
            "Your application was sent to Acme.\n\nBeware of fraud: Acme will never ask for money"
            " for an offer letter.",
        ),
        (
            "RECEIVED",
            "Thank you for applying. If you are not selected, we will keep your profile for later.",
        ),
        (
            "REJECTED",
            "Hi Asha,\nThank you for your interest in Acme. After careful consideration, we have\n"
            "decided to move forward with other candidates. We wish you all the best.",
        ),
        (
            "REJECTED",
            "Thank you for taking the time to interview with us. Unfortunately, we will not be\n"
            "moving forward with your application at this time. If other roles fit, please apply.",
        ),
        ("REJECTED", "We regret to inform you that your profile was not suitable."),
        ("REJECTED", "Unfortunately you have not been shortlisted for this position."),
        ("REJECTED", "We could not proceed with your candidature."),
        ("REJECTED", "The position has now been filled. Thank you for applying."),
        ("REJECTED", "We\u2019ve chosen to pursue other applicants whose experience is closer."),
        (
            "INTERVIEW",
            "Hi Asha,\n\nWe liked your profile and would like to invite you to a 30 minute call\n"
            "with our CTO. Please pick a time here: https://cal.example.com/acme",
        ),
        ("INTERVIEW", "Your interview is scheduled for 5 January at 11:00 on Google Meet."),
        ("INTERVIEW", "Congratulations! You have been shortlisted for the next round."),
        ("INTERVIEW", "Thanks for applying to Acme. I'd love to chat with you this week."),
        (
            "TEST",
            "Thank you for applying. As the next step, please complete the attached assignment\n"
            "within 3 days.",
        ),
        ("TEST", "You are invited to a HackerRank test for AI Engineer at Acme."),
        ("OFFER", "We are delighted to offer you the position of AI Engineer."),
        ("INTERVIEW", "We are happy to offer you an interview. Please schedule your interview."),
        (None, "Acme shipped a new version. Read our engineering blog to learn more."),
        (None, "10 new jobs for you: AI Engineer at Acme, Data Analyst at Globex. See all jobs."),
        (
            None,
            "Sure, see you then.\n\nOn Mon, 21 Dec 2026 at 10:00, Asha <asha@example.com> wrote:\n"
            "> Thank you for the invitation to the interview.",
        ),
    ],
)
def test_an_answer_is_understood(kind: str | None, text: str) -> None:
    assert classify(mail(text, subject="Acme")) == kind


@pytest.mark.parametrize(
    ("subject", "kind"),
    [
        ("Interview invitation: AI Engineer", "INTERVIEW"),
        ("Asha, your application was sent to Acme", "RECEIVED"),
        ("Update on your application", None),
    ],
)
def test_a_subject_can_say_it_all(subject: str, kind: str | None) -> None:
    assert classify(mail("", subject=subject)) == kind


@pytest.mark.parametrize(
    ("changes", "company", "fits"),
    [
        ({}, "Acme Technologies Pvt. Ltd.", True),
        ({"sender_name": "HR", "sender_address": "hr@mail.acme.co.in"}, "Acme", True),
        ({"sender_name": "Lever", "sender_address": "no-reply@hire.lever.co"}, "Acme", True),
        ({"sender_name": "Globex", "sender_address": "hr@globex.com", "subject": "Hi"}, "Acme", 0),
        (
            {"sender_name": "Acmeville", "sender_address": "a@acmeville.com", "subject": ""},
            "Acme",
            0,
        ),
    ],
)
def test_the_company_must_be_meant(changes: dict[str, str], company: str, fits: object) -> None:
    assert names_company(mail("We use tools made by Acme.", **changes), company) is bool(fits)


def test_a_mail_through_a_job_site_names_the_company_in_its_text() -> None:
    values = {"sender_name": "Naukri", "sender_address": "info@naukri.com", "subject": "Update"}
    assert names_company(mail("You applied to AI Engineer at Acme Labs.", **values), "Acme Labs")


def add_job(store: JobStore, number: int, title: str, days_ago: float, **changes: Any) -> int:
    status = changes.pop("status", JobStatus.APPLIED)
    company = changes.pop("company", "Acme")
    link = f"https://jobs.example.com/{number}"
    job = store.record(JobPosting(portal="linkedin", url=link, title=title, company=company))
    store.set_status(job.job_id, status)
    at = (NOW - timedelta(days=days_ago)).isoformat(timespec="seconds")
    store._conn.execute("UPDATE job_events SET created_at = ? WHERE job_id = ?", (at, job.job_id))
    return job.job_id


def test_an_answer_goes_to_the_job_it_names(db: sqlite3.Connection) -> None:
    jobs, replies = JobStore(db), ReplyStore(db)
    first = add_job(jobs, 1, "AI Engineer", 5)
    second = add_job(jobs, 2, "Data Analyst", 3)
    applications = replies.applications(NOW)
    assert [a.job_id for a in applications] == [second, first]

    named = mail("Please complete the online test for the AI Engineer role.")
    found = replies.add(named, applications)
    assert found is not None
    assert (found.application.job_id, found.kind) == (first, "TEST")
    assert replies.add(named, applications) is None  # only once

    unnamed = replies.add(mail("We regret to inform you."), applications)
    assert unnamed is not None
    assert unnamed.application.job_id == second  # the last one before the answer
    assert replies.standing(first) == "TEST"
    assert replies.standing(second) == "REJECTED"
    assert [reply["kind"] for reply in replies.latest()] == ["REJECTED", "TEST"]


def test_only_answers_after_the_application_count(db: sqlite3.Connection) -> None:
    add_job(JobStore(db), 1, "AI Engineer", 2)
    replies = ReplyStore(db)
    applications = replies.applications(NOW)
    old = mail("We regret to inform you.", received_at=NOW - timedelta(days=5))
    assert replies.add(old, applications) is None
    # The user confirmed only hours after submitting.
    quick = mail("Thank you for applying.", received_at=NOW - timedelta(days=2, hours=3))
    assert replies.add(quick, applications) is not None


def test_an_answer_proves_that_it_was_sent(db: sqlite3.Connection) -> None:
    jobs, replies = JobStore(db), ReplyStore(db)
    job_id = add_job(jobs, 1, "AI Engineer", 1, status=JobStatus.AWAITING_REVIEW)
    applications = replies.applications(NOW)
    assert replies.add(mail("Can you share your notice period?"), applications) is None
    assert jobs.get(job_id)["status"] == "AWAITING_REVIEW"
    assert replies.add(mail("Thank you for applying as AI Engineer."), applications)
    assert jobs.get(job_id)["status"] == "APPLIED"


# The first is how American Express words it.
@pytest.mark.parametrize(
    ("subject", "text"),
    [
        (
            "Please confirm your identity",
            "Thank you for your interest in working at Acme. Before you get started with your"
            " application, please confirm your identity using the one-time passcode below: 481592"
            " This code will expire in 10 minutes.",
        ),
        ("Your verification code", "Thank you for applying at Acme.\n481592\nThis code expires."),
        ("Verify your email address", "Thanks for your application at Acme. Click the link."),
        ("Acme Careers", "To submit your application, sign in with the code 481592."),
    ],
)
def test_an_email_for_the_login_is_no_answer(
    db: sqlite3.Connection, subject: str, text: str
) -> None:
    jobs, replies = JobStore(db), ReplyStore(db)
    begun = add_job(jobs, 1, "AI Engineer", 0, status=JobStatus.AWAITING_REVIEW)
    asks = mail(f"{text} It is for AI Engineer.", subject)
    assert not confirms(asks, "Acme", "AI Engineer")
    assert replies.add(asks, replies.applications(NOW)) is None
    assert jobs.get(begun)["status"] == "AWAITING_REVIEW"
    jobs.set_status(begun, JobStatus.APPLIED)
    assert replies.add(asks, replies.applications(NOW)) is None


@pytest.mark.parametrize(
    ("text", "is_proof"),
    [
        ("Thank you for your interest in working at Acme.", False),
        ("Thank you for your interest in our company. Your profile was created.", False),
        ("Thank you for your interest in the AI Engineer role. We will look at it.", True),
        ("Thank you for your interest in joining Acme. We received your application.", True),
        ("Thank you for applying. Your application number is 481592.", True),
        ("Thank you for applying. You can sign in to see how it stands.", True),
    ],
)
def test_thanks_for_the_interest_alone_prove_nothing(text: str, is_proof: bool) -> None:
    assert confirms(mail(text, "Acme Careers"), "Acme", "AI Engineer") is is_proof


def test_a_confirmation_without_the_title_needs_the_only_application(
    db: sqlite3.Connection,
) -> None:
    jobs, replies = JobStore(db), ReplyStore(db)
    open_ones = [
        add_job(jobs, number, title, 1, status=JobStatus.AWAITING_REVIEW)
        for number, title in enumerate(("AI Engineer", "Data Analyst"), start=1)
    ]
    applications = replies.applications(NOW)
    assert replies.add(mail("Thank you for applying."), applications) is None  # to which job?
    portal = {"sender_name": "Naukri", "sender_address": "info@naukri.com"}
    received = mail("Your application was sent to Acme.", **portal)
    only = [a for a in applications if a.job_id == open_ones[0]]
    assert replies.add(received, only) is None  # not from the company itself
    assert replies.add(mail("Thank you for applying."), only)
    assert jobs.get(open_ones[0])["status"] == "APPLIED"
    assert jobs.get(open_ones[1])["status"] == "AWAITING_REVIEW"


def test_a_person_writing_counts_but_a_newsletter_does_not(db: sqlite3.Connection) -> None:
    add_job(JobStore(db), 1, "AI Engineer", 2)
    replies = ReplyStore(db)
    applications = replies.applications(NOW)
    assert replies.add(mail("What is new at Acme", is_bulk=True), applications) is None
    found = replies.add(mail("Can you share your notice period?"), applications)
    assert found is not None
    assert found.kind == "OTHER"


def test_the_user_can_correct_an_answer(db: sqlite3.Connection) -> None:
    job_id = add_job(JobStore(db), 1, "AI Engineer", 2)
    replies = ReplyStore(db)
    applications = replies.applications(NOW)
    wrong = mail("We regret to inform you.")
    replies.add(wrong, applications)
    replies.detach(replies.of_job(job_id)[0]["id"])
    assert replies.standing(job_id) is None
    assert replies.add(wrong, applications) is None  # does not come back
    replies.set_by_user(job_id, ReplyKind.INTERVIEW)
    assert replies.standing(job_id) == "INTERVIEW"
    with pytest.raises(KeyError):
        replies.detach(99)
    with pytest.raises(KeyError):
        replies.set_by_user(99, ReplyKind.OFFER)


@pytest.mark.parametrize(
    ("newest_first", "expected"),
    [
        ([], None),
        (["OTHER", "INTERVIEW", "RECEIVED"], "INTERVIEW"),
        (["REJECTED", "INTERVIEW"], "REJECTED"),
        (["RECEIVED"], "RECEIVED"),
        (["NONE", "REJECTED"], None),
        (["INTERVIEW", "NONE"], "INTERVIEW"),
    ],
)
def test_how_an_application_stands(newest_first: list[str], expected: str | None) -> None:
    assert standing(map(ReplyKind, newest_first)) == expected


def test_a_reminder_comes_once_after_a_week_of_silence(db: sqlite3.Connection) -> None:
    jobs, replies = JobStore(db), ReplyStore(db)
    silent = add_job(jobs, 1, "AI Engineer", 8)
    received = add_job(jobs, 2, "Data Analyst", 9, company="Globex")
    answered = add_job(jobs, 3, "ML Engineer", 10, company="Initech")
    add_job(jobs, 4, "Developer", 3, company="Umbrella")
    add_job(jobs, 5, "Developer", 80, company="Hooli")
    replies.set_by_user(received, ReplyKind.RECEIVED)
    replies.set_by_user(answered, ReplyKind.REJECTED)
    assert [a.job_id for a in replies.to_follow_up(7, NOW)] == [received, silent]
    replies.close_follow_up(silent, drafted=True)
    replies.close_follow_up(received, drafted=False)
    assert replies.to_follow_up(7, NOW) == []


def test_emails_of_all_kinds_are_read() -> None:
    html = (
        b'From: "Acme Careers" <careers@acme.com>\r\nSubject: =?utf-8?q?Gr=C3=BC=C3=9Fe?=\r\n'
        b"Message-ID: <1@acme>\r\nDate: Mon, 28 Dec 2026 10:00:00 +0530\r\n"
        b"Content-Type: text/html; charset=utf-8\r\nList-Unsubscribe: <x>\r\n\r\n"
        b"<style>p{}</style><p>We regret to inform you.</p>"
    )
    read = read_mail(html)
    assert read is not None
    assert (read.sender_name, read.sender_address) == ("Acme Careers", "careers@acme.com")
    assert (read.subject, read.is_bulk) == ("Gr\u00fc\u00dfe", True)
    assert read.text == "We regret to inform you."
    assert read.received_at == datetime(2026, 12, 28, 4, 30, tzinfo=UTC)


@pytest.mark.parametrize(
    "raw",
    [
        b"",
        b"From: \r\n\r\nHello",
        b"From: a@b.com\r\nDate: nonsense\r\n\r\nHello",
        b"From: a@b.com\r\nDate: Mon, 28 Dec 2026 10:00:00 +0530\r\n"
        b"Content-Type: text/plain; charset=made-up\r\n\r\nHello",
    ],
)
def test_a_broken_email_is_left_out(raw: bytes) -> None:
    assert read_mail(raw) is None
