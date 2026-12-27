"""The automation must never submit an application."""

import re
from collections.abc import Callable
from pathlib import Path

import pytest
from playwright.sync_api import Page

from job_copilot.automation import click_guard
from job_copilot.automation.click_guard import (
    UnsafeClickError,
    choose_option,
    click_next,
    close_list,
    open_list,
    submissions_blocked,
)

URL = "https://jobs.example.com/apply"
COUNT = "onclick='window.clicks = (window.clicks || 0) + 1'"


def clicks(page: Page) -> int:
    return int(page.evaluate("window.clicks || 0"))


@pytest.mark.parametrize("label", ["Next", "NEXT", "Continue", "Save & Continue", "Review"])
def test_next_step_buttons_are_clicked(site: Callable[..., Page], label: str) -> None:
    page = site({URL: f"<form><input><button type=button {COUNT}>{label}</button></form>"})
    assert click_next(page)
    assert clicks(page) == 1


def test_linkedins_review_button_only_shows_the_summary(site: Callable[..., Page]) -> None:
    label = "aria-label='Review your application'"
    page = site({URL: f"<button type=button {label} {COUNT}>Review</button>"})
    assert click_next(page)


def test_buttons_behind_a_pop_up_are_ignored(site: Callable[..., Page]) -> None:
    behind = f"<button type=button {COUNT}>Next</button>"
    page = site({URL: f"{behind}<div role=dialog><button type=button>Next</button></div>"})
    assert click_next(page, in_dialog=True)
    assert clicks(page) == 0


@pytest.mark.parametrize(
    "button",
    [
        "<button type=button {}>SUBMIT APPLICATION</button>",  # Lever's real submit button
        "<button {}>Submit Application</button>",  # Ashby's
        "<button type=button {}>Apply</button>",
        "<button type=button {}>Easy Apply</button>",
        "<button type=button {}>Continue and submit</button>",
        "<button type=button {}>Finish</button>",
        "<button type=button {}>Weiter</button>",
        "<button type=button {}></button>",
        # The wording is fine, but something else says it submits.
        "<button type=button aria-label='Submit application' {}>Continue</button>",
        "<button type=button title='Send application' {}>Next</button>",
        "<form><button {}>Next</button></form>",
        "<form><input type=submit value=Next {}></form>",
        "<a href='/submit' {}>Next</a>",
        "<button type=button disabled {}>Next</button>",
        "<button type=button style='display:none' {}>Next</button>",
        # Two candidates: unclear which one is right.
        "<button type=button {0}>Next</button><button type=button {0}>Continue</button>",
    ],
)
def test_every_other_button_is_left_to_the_user(site: Callable[..., Page], button: str) -> None:
    page = site({URL: button.format(COUNT)})
    assert not click_next(page)
    assert clicks(page) == 0


def test_only_list_options_can_be_chosen(site: Callable[..., Page]) -> None:
    page = site(
        {
            URL: f"<div role=option {COUNT}>Pune</div><button role=option {COUNT}>Pune</button>"
            f"<form><button {COUNT}><span role=option>Pune</span></button></form>"
        }
    )
    plain, button, nested = page.locator("[role=option]").element_handles()
    choose_option(plain)
    assert clicks(page) == 1
    for unsafe in (button, nested):
        with pytest.raises(UnsafeClickError):
            choose_option(unsafe)
    assert clicks(page) == 1


def test_only_a_searchable_lists_own_text_box_can_be_opened(site: Callable[..., Page]) -> None:
    page = site(
        {
            URL: f"<input role=combobox {COUNT}><input type=submit role=combobox {COUNT}>"
            f"<button role=combobox {COUNT}>Submit</button><input {COUNT}>"
            f"<button {COUNT}><input role=combobox></button>"
        }
    )
    good, *unsafe = page.locator("[role=combobox], input").element_handles()
    open_list(good)
    assert clicks(page) == 1
    for element in unsafe:
        with pytest.raises(UnsafeClickError):
            open_list(element)
    assert clicks(page) == 1


def test_a_page_cannot_submit_itself_while_the_automation_works(site: Callable[..., Page]) -> None:
    page = site({URL: "<form action='/sent'><input name=a><button>Send</button></form>"})
    page.evaluate("document.forms[0].addEventListener('submit', () => { window.sent = true })")
    with submissions_blocked(page):
        page.evaluate("document.forms[0].requestSubmit()")
        assert page.evaluate("window.sent") is None
        assert page.url == URL
    # The user's own submit must work afterwards.
    page.evaluate(
        "document.forms[0].addEventListener('submit', e => e.preventDefault());"
        "document.forms[0].requestSubmit()"
    )
    assert page.evaluate("window.sent") is True


def test_only_a_plain_list_button_is_opened(site: Callable[..., Page]) -> None:
    page = site(
        {
            URL: f"<button type=button aria-haspopup=listbox {COUNT}>Home</button>"
            f"<form><button aria-haspopup=listbox {COUNT}>Send</button></form>"
            f"<button type=button aria-haspopup=menu {COUNT}>Menu</button>"
        }
    )
    good, *unsafe = page.locator("button").element_handles()
    open_list(good)
    close_list(good)
    assert clicks(page) == 1
    for element in unsafe:
        for action in (open_list, close_list):
            with pytest.raises(UnsafeClickError):
                action(element)
    assert clicks(page) == 1


def test_nothing_outside_the_guard_can_click_or_press_keys() -> None:
    banned = re.compile(
        r"\.(click|dblclick|tap|press|press_sequentially|dispatch_event|submit|requestSubmit)\("
        r"|\.(keyboard|mouse|touchscreen)\b"
    )
    guard = Path(click_guard.__file__)
    package = guard.parents[1]
    for path in package.rglob("*.py"):
        if path != guard:
            assert not banned.search(path.read_text(encoding="utf-8")), path.name
