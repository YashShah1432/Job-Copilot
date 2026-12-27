"""Noticing a sent application, on made-up pages worded like the real ones."""

from collections.abc import Callable

import pytest
from playwright.sync_api import Page

from job_copilot.automation.sent import SentCheck

URL = "https://jobs.lever.co/acme/1/apply"
FORM = "<h1>Apply</h1><label>Name <input></label><label>Email <input></label>"


@pytest.mark.parametrize(
    "text",
    [
        "Thank you for applying.",
        "Thanks for your application!",
        "Application submitted!",
        "Your application was sent to Acme!",
        "Your application has been successfully submitted.",
        "Success. We\u2019ve received your application",
        "You have successfully applied to 'AI Engineer'",
        "Applied successfully",
    ],
)
def test_confirmations_are_noticed(site: Callable[..., Page], text: str) -> None:
    page = site({URL: FORM})
    check = SentCheck(page)
    assert not check.is_sent()
    page.set_content(f"<p>{text}</p>")
    assert check.is_sent()


@pytest.mark.parametrize(
    "text",
    [
        "Once your application has been submitted, it cannot be changed.",
        "Your application was not submitted. Please correct the errors.",
        "You will get an email after your application was received.",
        "Only applications submitted here are read.",
        "Thank you for your interest in Acme.",
        "",
    ],
)
def test_other_words_are_no_confirmation(site: Callable[..., Page], text: str) -> None:
    page = site({URL: FORM})
    check = SentCheck(page)
    page.set_content(f"<p>{text}</p>")
    assert not check.is_sent()


def test_a_form_that_is_still_there_was_not_sent(site: Callable[..., Page]) -> None:
    page = site({URL: FORM})
    check = SentCheck(page)
    page.set_content(f"<p>Resume submitted successfully</p>{FORM}")
    assert not check.is_sent()


def test_words_that_were_there_before_say_nothing(site: Callable[..., Page]) -> None:
    line = "<p>You have applied to 2 jobs here</p>"
    page = site({URL: line + FORM})
    check = SentCheck(page)
    page.set_content(line)
    assert not check.is_sent()


@pytest.mark.parametrize(
    "address",
    [
        "https://jobs.lever.co/acme/1/thanks",
        "https://job-boards.greenhouse.io/embed/job_app/confirmation?for=acme&token=1",
        "https://smartapply.indeed.com/beta/indeedapply/form/post-apply",
    ],
)
def test_the_address_can_tell_it_too(site: Callable[..., Page], address: str) -> None:
    page = site({URL: FORM, address: "<p>Danke</p>"})
    check = SentCheck(page)
    page.goto(address)
    assert check.is_sent()


def test_a_message_in_a_frame_counts(site: Callable[..., Page]) -> None:
    inner = "https://boards.greenhouse.io/embed/job_app?for=acme&token=1"
    done = "https://boards.greenhouse.io/embed/job_app/done"
    page = site(
        {
            URL: f"<iframe src='{inner}'></iframe>",
            inner: FORM,
            done: "<p>Thank you for applying</p>",
        }
    )
    page.wait_for_timeout(200)
    check = SentCheck(page)
    page.evaluate("url => { document.querySelector('iframe').src = url }", done)
    page.wait_for_timeout(300)
    assert check.is_sent()


def test_a_closed_page_is_not_a_sent_one(site: Callable[..., Page]) -> None:
    page = site({URL: FORM})
    check = SentCheck(page)
    page.close()
    assert not check.is_sent()
