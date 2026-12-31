"""The automation must never submit an application."""

import re
from collections.abc import Callable
from pathlib import Path

import pytest
from playwright.sync_api import FilePayload, Page

from job_copilot.automation import click_guard
from job_copilot.automation.click_guard import (
    UnsafeClickError,
    choose_option,
    click_next,
    close_list,
    decline_cookies,
    open_form,
    open_list,
    pass_notice,
    press_choice,
    press_lone_button,
    submissions_blocked,
    type_code,
    upload_with_button,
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


JOB = '<script type=\'application/ld+json\'>{"@type": "JobPosting"}</script>'


@pytest.mark.parametrize(
    "button",
    [
        "<button type=button {}>Apply now</button>",
        "<button {}>Apply for this job</button>",  # outside a form, so it cannot send one
        "<a href='https://jobs.lever.co/acme/7' {}>APPLY NOW</a>",
        "<a href='#form' {0}>Apply</a><a href='#form' {0}>Apply</a>",
        "<div role=button {}>I'm interested</div>",
        "<a href='/apply' {}>Apply for Position</a>",
        "<button type=button {}>Apply to this role now</button>",
        "<button type=button {}>Start your application</button>",
        "<button type=button {}>Register And Apply</button>",
        # The same button at the top and the bottom of a page about one job.
        JOB
        + "<button type=button {0}>Apply now</button><button type=button {0}>Apply now</button>",
    ],
)
def test_a_company_advert_leads_to_its_form(site: Callable[..., Page], button: str) -> None:
    page = site({URL: button.format(COUNT) if JOB not in button else button.replace("{0}", COUNT)})
    page.evaluate("addEventListener('click', event => event.preventDefault())")
    assert open_form(page)
    assert clicks(page) == 1


@pytest.mark.parametrize(
    "button",
    [
        "<button type=button {}>Submit application</button>",
        "<button type=button {}>Easy Apply</button>",
        "<button type=button {}>1-Click Apply</button>",
        "<div id=ChatbotMain><button type=button {}>I'm interested</button></div>",
        "<button type=button {}>Apply filters</button>",
        "<button type=button {}>Apply and send my profile</button>",
        "<button type=button {}>Send your application</button>",
        "<button type=button {}>Apply with LinkedIn</button>",
        "<form><input name=email><button type=button {}>Apply</button></form>",  # this may send it
        "<button type=button disabled {}>Apply</button>",
        "<button type=button style='display:none' {}>Apply</button>",
        "<a href='mailto:jobs@acme.example.com' {}>Apply</a>",
        "<a href='https://www.linkedin.com/jobs/view/1' {}>Apply now</a>",
        # A list of jobs: nobody can tell which one is meant.
        "<button type=button {0}>Apply</button><button type=button {0}>Apply</button>",
        "<a href='/jobs/1' {0}>Apply</a><a href='/jobs/2' {0}>Apply</a>",
    ],
)
def test_other_ways_to_apply_are_left_to_the_user(site: Callable[..., Page], button: str) -> None:
    page = site({URL: button.format(COUNT)})
    assert open_form(page) is None
    assert clicks(page) == 0


@pytest.mark.parametrize(
    "portal", ["https://www.naukri.com/job-1", "https://www.linkedin.com/jobs/view/1/"]
)
def test_apply_is_never_pressed_on_a_portal(site: Callable[..., Page], portal: str) -> None:
    page = site({portal: f"{JOB}<button type=button {COUNT}>Apply</button>"})
    assert open_form(page) is None
    assert clicks(page) == 0


def test_a_button_that_did_not_help_is_not_pressed_again(site: Callable[..., Page]) -> None:
    later = f"<button type=button {COUNT}>Apply Manually</button>"
    page = site({URL: f"<button type=button>Apply</button>{later}"})
    assert open_form(page) is None  # two ways, so unclear
    assert open_form(page, frozenset(["apply"])) == "apply manually"
    assert clicks(page) == 1


def test_a_cookie_notice_does_not_stop_the_way_to_the_form(
    site: Callable[..., Page], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(click_guard, "CLICK_WAIT_MS", 300)
    notice = "<div style='position:fixed; inset:0; background:white'>We use cookies</div>"
    page = site({URL: f"<button type=button {COUNT}>Apply now</button>{notice}"})
    assert open_form(page) == "apply now"
    assert clicks(page) == 1


COOKIES = "We use cookies and similar technologies to improve your experience on this website."


@pytest.mark.parametrize(
    "label",
    ["Reject All", "Decline all non-necessary cookies", "Only Necessary Cookies", "Decline"],
)
def test_only_needed_cookies_are_allowed(site: Callable[..., Page], label: str) -> None:
    accept = "<button type=button onclick='window.accepted = true'>Accept All Cookies</button>"
    refuse = f"<button type=button {COUNT}>{label}</button>"
    page = site({URL: f"<main><input></main><div><p>{COOKIES}</p>{accept}{refuse}</div>"})
    decline_cookies(page)
    assert clicks(page) == 1
    assert not page.evaluate("window.accepted")


@pytest.mark.parametrize(
    "content",
    [
        f"<p>{COOKIES}</p><button type=button {COUNT}>Accept all</button>",
        # "Decline" can also be the answer to an offer or a question.
        f"<div><p>Do you accept this invitation to an interview at our office?</p>"
        f"<button type=button {COUNT}>Decline</button></div>",
        f"<div><p>{COOKIES}</p><input type=text><button type=button {COUNT}>Reject</button></div>",
    ],
)
def test_nothing_else_is_declined(site: Callable[..., Page], content: str) -> None:
    page = site({URL: content})
    decline_cookies(page)
    assert clicks(page) == 0


def test_the_job_is_found_on_a_page_with_several(site: Callable[..., Page]) -> None:
    cards = "".join(
        f"<div><h3>{title}</h3><p>Remote</p><button type=button onclick='window.job = {number}'>"
        "Apply \u2192</button></div>"
        for number, title in enumerate(("Data Analyst", "AI Engineer", "Senior AI Engineer (US)"))
    )
    page = site({URL: f"<h1>Careers</h1><section>{cards}</section>"})
    assert open_form(page) is None
    assert open_form(page, title="Tester") is None
    assert open_form(page, title="Engineer") is None  # two of them have it in their name
    assert page.evaluate("window.job") is None
    for number, title in enumerate(("Data Analyst", "AI Engineer", "Senior AI Engineer")):
        assert open_form(page, title=title) == "apply"
        assert page.evaluate("window.job") == number


def test_the_same_button_twice_belongs_to_the_job_in_the_heading(
    site: Callable[..., Page],
) -> None:
    def button(number: int) -> str:
        return f"<button type=button onclick='window.job = {number}'>Apply now</button>"

    text = "<div style='height:900px'>What you will do</div>"
    beside = f"<div style='position:absolute; top:20px; right:0'>{button(1)}</div>"
    page = site({URL: f"<h1>AI Engineer</h1><div>{text}{button(2)}</div>{beside}"})
    assert open_form(page) is None
    assert open_form(page, title="AI Engineer") == "apply now"
    assert page.evaluate("window.job") == 1
    others = f"<div><h3>Tester</h3>{button(3)}</div><div><h3>Analyst</h3>{button(4)}</div>"
    page.set_content(f"<h1>AI Engineer</h1>{text}<section><p>Similar jobs</p>{others}</section>")
    assert open_form(page, title="AI Engineer") is None


@pytest.mark.parametrize(
    ("button", "is_pressed"),
    [
        ("<button type=button {}>Upload resume</button>", True),
        ("<button type=button {}>Upload Resume/CV</button>", True),
        ("<form><button {}>Upload resume</button></form>", False),  # it would send the form
        ("<button type=button {}>Upload photo</button>", False),
        ("<button type=button {}>Upload resume and apply</button>", False),
    ],
)
def test_a_button_can_take_the_resume(
    site: Callable[..., Page], button: str, is_pressed: bool
) -> None:
    chooser = """onclick="window.clicks = 1; const f = document.createElement('input');
      f.type = 'file'; f.onchange = () => window.file = f.files[0].name; f.click()\""""
    page = site({URL: button.format(chooser)})
    file = FilePayload(name="Asha_Resume.pdf", mimeType="application/pdf", buffer=b"%PDF-1.7")
    assert upload_with_button(page, file) is is_pressed
    assert clicks(page) == int(is_pressed)
    assert page.evaluate("window.file || ''") == ("Asha_Resume.pdf" if is_pressed else "")


def test_only_yes_and_no_of_a_question_can_be_pressed(site: Callable[..., Page]) -> None:
    button = "<button type={} aria-pressed=false>{}</button>"
    page = site(
        {
            URL: "<div role=group>"
            + button.format("button", "Yes")
            + button.format("button", "Submit")
            + button.format("submit", "Yes")
            + "</div>"
            + button.format("button", "Yes")
        }
    )
    allowed, *others = page.locator("button").element_handles()
    press_choice(allowed)
    for other in others:
        with pytest.raises(UnsafeClickError):
            press_choice(other)


@pytest.mark.parametrize(
    ("html", "kind", "is_there"),
    [
        ("<button>Send verification code</button><button>Cancel</button>", "send_code", True),
        ("<input disabled value='a@b.co'><button>Send code</button>", "send_code", True),
        ("<button>Continue</button>", "go_on", True),
        ("<button disabled>Continue</button>", "go_on", False),
        ("<button>Send application</button>", "send_code", False),
        ("<button>Send me an email</button>", "send_code", False),
        # Something can be filled in, or an application can be sent.
        ("<input><button>Continue</button>", "go_on", False),
        ("<button>Continue</button><button>Submit application</button>", "go_on", False),
        ("<button>Next</button><button>Continue</button>", "go_on", False),
    ],
)
def test_a_lone_button_of_a_login(
    site: Callable[..., Page], html: str, kind: str, is_there: bool
) -> None:
    page = site({"https://acme.b2clogin.com/a": html})
    page.evaluate("addEventListener('click', () => { window.pressed = true })")
    assert press_lone_button(page, kind) is is_there
    assert page.evaluate("window.pressed === true") is is_there


@pytest.mark.parametrize("code", ["48\n", "4 8", "", "48\r", "Enter+", "٤٨"])
def test_only_letters_and_digits_are_typed_as_a_code(site: Callable[..., Page], code: str) -> None:
    page = site({"https://acme.example/": "<form onsubmit='window.sent = true'><input></form>"})
    box = page.query_selector("input")
    assert box
    with pytest.raises(ValueError, match="letters and digits"):
        type_code(page, box, code)
    assert box.input_value() == ""
    type_code(page, box, "4A8")
    assert box.input_value() == "4A8"
    assert page.evaluate("window.sent") is None


def notice(text: str, more: str = "", tag: str = "dialog open") -> str:
    closing = tag.split()[0]
    return f"<{tag}><p>{text}</p>{more}<button type=button {COUNT}>OK</button></{closing}>"


CANCEL = "<button type=button onclick=\"document.title = 'cancelled'\">Cancel</button>"


@pytest.mark.parametrize(
    "window",
    [
        # Oracle's own careers site
        notice(
            "<h2>Before you apply</h2>Important: Ensure your resume and job application contain"
            " accurate and identical information. You will not be able to edit after submission.",
            "<button type=button aria-label=Close></button>",
        ),
        notice("Please login to apply for this job", CANCEL, "div role=dialog"),  # PeopleStrong
        notice("You need to sign in with your account to continue.", CANCEL, "div aria-modal=true"),
    ],
)
def test_a_notice_after_apply_is_passed(site: Callable[..., Page], window: str) -> None:
    page = site({URL: window})
    assert pass_notice(page)
    assert clicks(page) == 1
    assert page.title() != "cancelled"


@pytest.mark.parametrize(
    "window",
    [
        notice("Do you want to apply for this job?", CANCEL),
        notice("Before you apply: your profile will be sent to the company."),
        notice("Before you apply, note that by continuing you accept our terms."),
        notice("Please log in to apply. Do you agree to our privacy policy?"),
        notice("Your session has ended."),
        notice("Please log in to apply.", "<input type=email>"),
        notice("Please log in to apply.", "<button type=button>Send application</button>"),
        notice("Please log in to apply.", f"<button type=button {COUNT}>Continue</button>"),
        notice("Please log in to apply.", tag="div"),  # a part of the page, not a window over it
        notice("Please log in to apply.", tag="div role=dialog hidden"),
        notice("Before you apply, read this. " + "It is long. " * 60),
    ],
)
def test_any_other_window_is_left_to_the_user(site: Callable[..., Page], window: str) -> None:
    page = site({URL: window})
    assert not pass_notice(page)
    assert clicks(page) == 0


def test_a_notice_of_a_portal_is_never_passed(site: Callable[..., Page]) -> None:
    address = "https://www.linkedin.com/jobs/view/1"
    page = site({address: notice("Please log in to apply.")})
    assert not pass_notice(page)
    assert clicks(page) == 0
