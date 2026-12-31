"""From a company's advert to its form or login, on pages built like the real ones."""

from collections.abc import Callable

import pytest
from playwright.sync_api import Page

from job_copilot.automation import assistant
from job_copilot.automation.assistant import go_to_form
from job_copilot.automation.click_guard import open_form
from job_copilot.automation.form_reader import has_form

URL = "https://careers.example.com/job/7"
FORM = "https://careers.example.com/form"
LOGIN = "https://login.example.com/"
FIELDS = "<label>Name <input></label><label>Email <input></label><label>Resume <input type=file>"
APPLY = f"<a href='{FORM}'>Apply now</a>"


def test_a_button_that_appears_late_is_found(
    site: Callable[..., Page], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(assistant, "FORM_WAIT_MS", 5000)
    late = f'setTimeout(() => document.body.insertAdjacentHTML("beforeend", `{APPLY}`), 2500)'
    page = site({URL: f"<h1>Engineer</h1><input type=search><script>{late}</script>", FORM: FIELDS})
    assert go_to_form(page.context)
    assert page.url == FORM


def test_declining_cookies_may_load_the_page_again(site: Callable[..., Page]) -> None:
    decline = "sessionStorage.done = 1; location.reload()"
    notice = (
        "<div id=notice><p>We use cookies and similar technologies to improve this website for "
        f"everybody.</p><button type=button onclick='{decline}'>Reject all</button></div>"
        "<script>if (sessionStorage.done) notice.remove()</script>"
    )
    page = site({URL: f"<h1>Engineer</h1><input type=search>{APPLY}{notice}", FORM: FIELDS})
    assert go_to_form(page.context)
    assert page.url == FORM


@pytest.mark.parametrize("empty", ["", "<p>Loading...</p>"])
def test_empty_pages_on_the_way_to_a_login_are_waited_for(
    site: Callable[..., Page], monkeypatch: pytest.MonkeyPatch, empty: str
) -> None:
    monkeypatch.setattr(assistant, "FORM_WAIT_MS", 600)
    goes_on = f"<script>setTimeout(() => location.href = '{LOGIN}', 2500)</script>"
    login = "<label>Email <input type=email></label><label>Password <input type=password></label>"
    page = site({URL: f"<h1>Engineer</h1>{APPLY}", FORM: empty + goes_on, LOGIN: login})
    assert go_to_form(page.context)
    assert page.url == LOGIN


def test_a_page_with_words_can_also_go_on_by_itself(
    site: Callable[..., Page], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(assistant, "FORM_WAIT_MS", 1500)
    later = f"setTimeout(() => location.href = '{LOGIN}', 2300)"
    goes_on = f"<p>One moment, you will be taken to the login.</p><script>{later}</script>"
    login = "<label>Email <input type=email></label><label>Password <input type=password></label>"
    page = site({URL: f"<h1>Engineer</h1>{APPLY}", FORM: goes_on, LOGIN: login})
    assert go_to_form(page.context)
    assert page.url == LOGIN


def test_a_notice_between_the_advert_and_the_form_is_passed(site: Callable[..., Page]) -> None:
    text = "Before you apply: your resume and your application should say the same."
    page = site(
        {
            URL: "<h1>Engineer</h1>"
            "<button type=button onclick='box.showModal()'>Apply now</button>"
            f"<dialog id=box><p>{text}</p>"
            f"<button type=button onclick=\"location.href = '{FORM}'\">OK</button></dialog>",
            FORM: FIELDS,
        }
    )
    assert go_to_form(page.context)
    assert page.url == FORM


# How SuccessFactors builds it, at the top and at the bottom of the page.
MENU = f"""<span itemscope itemtype="http://schema.org/JobPosting"><h1>Data Scientist</h1>
<label>Select how often (in days) to receive an alert: <input value=7></label>
<div><button type=button aria-haspopup=true onclick="top1.hidden = false">Apply now</button>
<ul id=top1 role=menu hidden><li><a role=menuitem href="#">Start apply with LinkedIn</a></li>
<li><a role=menuitem href="{FORM}">Apply Now</a></li></ul></div>
<p>The advert</p>
<div><button type=button aria-haspopup=true>Apply now</button></div></span>"""


def test_apply_can_open_a_menu(site: Callable[..., Page], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(assistant, "FORM_WAIT_MS", 600)
    page = site({URL: MENU, FORM: FIELDS})
    assert not has_form(page)  # every how many days is a setting, not an application
    assert go_to_form(page.context, "Data Scientist")
    assert page.url == FORM


def test_other_things_in_the_menu_are_left_alone(site: Callable[..., Page]) -> None:
    page = site({URL: MENU.replace(">Apply Now<", ">Apply with Indeed<"), FORM: FIELDS})
    assert open_form(page) == "apply now"
    assert open_form(page, frozenset(["apply now"])) is None
    assert page.url == URL


def test_a_filled_in_name_is_a_form(site: Callable[..., Page]) -> None:
    assert has_form(site({URL: "<label>Name <input value='Asha Rao'></label>"}))
