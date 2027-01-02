"""Cookie notices, other windows over a page, and the browser's question about the location."""

from collections.abc import Callable

import pytest
from playwright.sync_api import Browser, Page

from job_copilot.automation.assistant import go_to_form
from job_copilot.automation.browser import refuse_questions
from job_copilot.automation.notices import (
    close_notices,
    describe_windows,
    give_location,
    wait_for_notices,
)

URL = "https://careers.example.com/job/7"
COOKIES = "We use cookies and similar technologies to improve your experience on this website."
ACCEPT = "<button onclick=\"press('accepted')\">Accept All Cookies</button>"
SCRIPT = """<script>window.pressed = []; const press = (what, id) => {
  pressed.push(what); if (id) document.getElementById(id).remove(); }</script>"""


def button(label: str, name: str = "", more: str = "") -> str:
    return f"<button {more} onclick=\"press('{name or label}')\">{label}</button>"


def notice(*buttons: str, text: str = COOKIES) -> str:
    return (
        f"<main><input></main><div id=note class=cookie-bar><p>{text}</p>{''.join(buttons)}</div>"
    )


def window(text: str, *buttons: str, more: str = "role=dialog") -> str:
    style = "position:fixed;inset:10% 20%;background:white"
    return (
        f"<h1>Engineer</h1><div id=box {more} style='{style}'><p>{text}</p>{''.join(buttons)}</div>"
    )


def pressed(page: Page, *, is_new: bool = False) -> list[str]:
    close_notices(page, is_new=is_new)
    found: list[str] = page.evaluate("window.pressed")
    return found


@pytest.mark.parametrize(
    "label",
    [
        "Reject All",
        "Decline all non-necessary cookies",
        "Only Necessary Cookies",
        "Decline",
        "Deny All",
        "Decline cookies",
        "Essential Only",
        "Agree to necessary",
        "Reject",
        "Reject All Cookies",
        "Continue without accepting",
        "I do not accept",
    ],
)
def test_cookies_are_refused_where_that_is_offered(site: Callable[..., Page], label: str) -> None:
    page = site({URL: SCRIPT + notice(button("Cookie Settings"), ACCEPT, button(label))})
    assert pressed(page) == [label]


@pytest.mark.parametrize("save", ["Confirm My Choices", "Save preferences", "Reject All"])
def test_cookies_are_switched_off_in_the_settings(site: Callable[..., Page], save: str) -> None:
    """As at Wipro and Quest Global, which have no button to refuse them."""
    panel = (
        "<div id=panel role=dialog hidden><h2>Privacy choices</h2>"
        "<p>Choose which cookies this website may use, and save your choice.</p>"
        "<label><input type=checkbox checked disabled>Required</label>"
        "<label><input id=ads type=checkbox checked>Advertising</label>"
        "<button id=stats role=switch aria-checked=true"
        " onclick=\"this.setAttribute('aria-checked', 'false')\">Analytics</button>"
        f"{button('Allow all')}{button(save, 'saved')}</div>"
    )
    opens = "<button onclick='panel.hidden = false'>Modify Cookie Preferences</button>"
    page = site({URL: SCRIPT + notice(opens, ACCEPT) + panel})
    assert pressed(page) == ["saved"]
    if save != "Reject All":
        assert not page.locator("#ads").is_checked()
        assert page.locator("#stats").get_attribute("aria-checked") == "false"


@pytest.mark.parametrize(
    ("other", "expected"),
    [
        (button("&times;", "closed"), "closed"),
        ("<button aria-label=Close onclick=\"press('closed')\"><svg></svg></button>", "closed"),
        (button("I Understand"), "I Understand"),  # as at Qualcomm
        ("", "accepted"),
    ],
)
def test_cookies_are_accepted_only_where_nothing_else_is_left(
    site: Callable[..., Page], other: str, expected: str, capsys: pytest.CaptureFixture[str]
) -> None:
    page = site({URL: SCRIPT + notice("<a href='/cookies'>Cookie Policy</a>", ACCEPT * 1, other)})
    if "Understand" in other:
        page.evaluate("document.querySelector('[onclick*=accepted]').remove()")
    assert pressed(page) == [expected]
    assert ("offers no way to refuse" in capsys.readouterr().out) == (expected == "accepted")


def test_on_a_portal_cookies_are_never_accepted(site: Callable[..., Page]) -> None:
    portal = "https://www.naukri.com/job-listings-7"
    page = site({portal: SCRIPT + notice(ACCEPT) + window("Join our newsletter", button("Close"))})
    assert pressed(page) == []
    page = site({portal: SCRIPT + notice(ACCEPT, button("Reject all"))})
    page.reload()
    assert pressed(page) == ["Reject all"]


def test_a_notice_in_a_shadow_or_a_frame_is_answered(site: Callable[..., Page]) -> None:
    inside = f"<div><p>{COOKIES}</p>{ACCEPT}{button('Reject all')}</div>"
    shadow = (
        f"{SCRIPT}<div id=host></div><script>host.attachShadow({{mode: 'open'}})"
        f".innerHTML = `{inside}`</script>"
    )
    assert pressed(site({URL: shadow})) == ["Reject all"]
    frame = "https://consent.trustarc.com/notice"
    other = "https://careers.example.com/job/8"
    page = site({other: f"<h1>Job</h1><iframe src='{frame}'></iframe>", frame: SCRIPT + inside})
    close_notices(page)
    assert page.frames[1].evaluate("pressed") == ["Reject all"]


@pytest.mark.parametrize(
    "content",
    [
        # "Decline" can also be the answer to an offer or a question.
        f"<div><p>Do you accept this invitation to an interview at our office in the city?</p>"
        f"{button('Decline')}</div>",
        f"<div><p>{COOKIES}</p><input type=text>{button('Reject')}</div>",
        f"<div><p>{COOKIES}</p><form>{button('Reject')}</form></div>",
        # The end of a page, with nothing to accept.
        f"<footer><p>{COOKIES}</p>{button('Cookie Settings')}{button('Close')}</footer>",
    ],
)
def test_nothing_else_is_declined(site: Callable[..., Page], content: str) -> None:
    assert pressed(site({URL: SCRIPT + content}), is_new=True) == []


@pytest.mark.parametrize(
    ("text", "label"),
    [
        ("Join our talent community and never miss a job!", "Close"),
        ("Get job alerts for roles like this one. <input type=email>", "No thanks"),
        ("Beware of fraud. We never ask candidates for money.", "OK"),
        ("How was your visit? Take our survey.", "Not now"),
        ("Share your location to see jobs near you.", "Don't allow"),
        ("You seem to be in India. Choose your country or region.", "Stay on this site"),
        ("Download our app for a better experience.", "Maybe later"),
    ],
)
@pytest.mark.parametrize("is_new", [True, False])
def test_windows_in_the_way_are_closed(
    site: Callable[..., Page], text: str, label: str, is_new: bool
) -> None:
    escaped = f'<button onclick="press(`{label}`)">{label}</button>'
    page = site({URL: SCRIPT + window(text, button("Subscribe"), escaped)})
    assert pressed(page, is_new=is_new) == [label]


def test_an_unknown_window_is_closed_only_before_applying(site: Callable[..., Page]) -> None:
    page = site({URL: SCRIPT + window("Happy new year from all of us!", button("Close"))})
    assert pressed(page) == []
    assert pressed(page, is_new=True) == ["Close"]


def test_a_step_of_the_application_that_offers_alerts_stays_open(site: Callable[..., Page]) -> None:
    step = window("Your application, step 2. Do you want job alerts too?", button("Close"))
    assert pressed(site({URL: SCRIPT + step})) == []


@pytest.mark.parametrize(
    "box",
    [
        window("Apply for this job <input type=file>", button("Close")),
        window("Log in to go on <input type=email><input type=password>", button("Close")),
        window("You have unsaved changes. Leave this page?", button("No"), button("Close")),
        window("Your application was submitted.", button("Close")),
        window("We sent a verification code to your email.", button("Close")),
        window("I agree to the terms of our talent community.", button("OK")),
        window("Shall we send you job alerts?", button("OK")),
        window("Get job alerts", "<form><button>Close</button></form>"),
    ],
)
@pytest.mark.parametrize("is_new", [True, False])
def test_windows_that_matter_stay_open(site: Callable[..., Page], box: str, is_new: bool) -> None:
    assert pressed(site({URL: SCRIPT + box}), is_new=is_new) == []


# Accenture's card between two steps
DECLARATION = (
    "Please declare your entire work history (if applicable) to ensure your latest employment"
    " details are updated.By clicking Continue, you agree that the information is"
    " complete,accurate and to the best of your knowledge."
)
ACCENTURE = "Complete Your Application ! Please review and update your profile details."


@pytest.mark.parametrize(
    ("text", "label"),
    [
        (ACCENTURE, "Continue"),
        ("We filled in your application from your resume. Please check it.", "Got it"),
        ("Your progress is saved after each step.", "OK"),
        ("Welcome! The application has five steps and takes ten minutes.", "Let's get started"),
        ("Tell us about yourself.", "Continue to application"),
    ],
)
@pytest.mark.parametrize("more", ["", button("x", "closed"), button("", "closed", "class=icon")])
def test_a_card_that_only_tells_something_is_passed(
    site: Callable[..., Page], text: str, label: str, more: str
) -> None:
    way_on = button(label, "went on")
    box = window(text, more, f"<form onsubmit='press(`sent`)'>{way_on}</form>")
    assert pressed(site({URL: SCRIPT + box})) == ["went on"]


@pytest.mark.parametrize(
    ("text", "label", "other"),
    [
        ("You have a saved application for this job.", "Continue where you left off", "Start over"),
        ("Would you like to use your draft?", "Continue saved application", "Delete draft"),
        ("Your session will expire in 2 minutes.", "Stay signed in", "Sign out"),
    ],
)
def test_it_goes_on_with_what_was_begun(
    site: Callable[..., Page], text: str, label: str, other: str
) -> None:
    page = site({URL: SCRIPT + window(text, button(other), button(label))})
    assert pressed(page) == [label]


@pytest.mark.parametrize(
    "box",
    [
        # More than that the details are right
        window(DECLARATION + " We will share it with third parties.", button("Continue")),
        window(DECLARATION + " You also accept our terms.", button("Continue")),
        window(DECLARATION + " Your application is then submitted.", button("Continue")),
        window(DECLARATION, button("Confirm")),
        window(DECLARATION, button("Submit")),
        window(DECLARATION, button("Continue"), button("Withdraw")),
        window(DECLARATION + "<input type=checkbox>", button("Continue")),
        window(DECLARATION, button("Continue")) + button("Submit"),  # on the page below
        window("Your application will be submitted now.", button("Continue")),
        window("Ready to go on?", button("Continue")),
        window("Your details will be replaced by those of the resume.", button("OK")),
        window("Something went wrong. Please fill in all mandatory fields.", button("OK")),
        window("Please review your details.", button("Continue"), button("Cancel")),
        window("Please review your details.", button("Continue"), button("Next")),
        window("Please review your details.", button("Confirm and apply")),
        window("Please review your details. <input type=checkbox>", button("Continue")),
        window("Please review your details. <select><option>1</select>", button("Continue")),
        window("Your draft is ready to submit.", button("Continue application")),
        window("Please review your details. " + "It is long. " * 60, button("Continue")),
    ],
)
def test_a_card_that_decides_something_stays(site: Callable[..., Page], box: str) -> None:
    page = site({URL: SCRIPT + box})
    assert pressed(page) == []
    assert "with [" in describe_windows(page)


@pytest.mark.parametrize("label", ["Continue", "I agree", "Agree and continue"])
def test_that_the_details_are_right_is_confirmed(
    site: Callable[..., Page], capsys: pytest.CaptureFixture[str], label: str
) -> None:
    page = site({URL: SCRIPT + window(DECLARATION, button("Cancel"), button(label))})
    assert pressed(page) == [label]
    assert "confirmed that" in capsys.readouterr().out


def test_a_card_on_a_portal_stays(site: Callable[..., Page]) -> None:
    address = "https://www.linkedin.com/jobs/view/1"
    page = site({address: SCRIPT + window(ACCENTURE, button("Continue"))})
    assert pressed(page) == []


def test_the_page_itself_is_no_window(site: Callable[..., Page]) -> None:
    whole = "<div style='position:fixed;inset:0;overflow:auto'><h1>Engineer</h1>{}</div>"
    page = site({URL: SCRIPT + whole.format("<p>Job alerts</p>" + button("Close"))})
    assert pressed(page, is_new=True) == []


def test_a_late_notice_is_waited_for(site: Callable[..., Page]) -> None:
    late = "setTimeout(() => document.body.insertAdjacentHTML('beforeend', late.innerHTML), 600)"
    held = f"<template id=late>{notice(ACCEPT, button('Reject all'))}</template>"
    page = site({URL: f"{SCRIPT}<h1>Engineer</h1>{held}<script>{late}</script>"})
    wait_for_notices(page, 5000)
    assert page.evaluate("pressed") == ["Reject all"]


def test_a_window_does_not_stop_the_way_to_the_form(site: Callable[..., Page]) -> None:
    form = "https://careers.example.com/form"
    close = "<button onclick='box.remove()'>No thanks</button>"
    page = site(
        {
            URL: window("Join our talent community", close) + f"<a href='{form}'>Apply now</a>",
            form: "<label>Name <input></label><label>Resume <input type=file></label>",
        }
    )
    assert go_to_form(page.context)
    assert page.url == form


ASK = """() => new Promise(done => navigator.geolocation.getCurrentPosition(
  () => done('seen'), error => done(error.code === 1 ? 'refused' : 'allowed'), {timeout: 1000}))"""
STATE = "async name => (await navigator.permissions.query({name})).state"


def test_no_site_sees_the_location_unless_it_needs_it(
    browser: Browser, capsys: pytest.CaptureFixture[str]
) -> None:
    context = browser.new_context()
    needs = "Please enable your location to continue with your application."
    context.route(
        "**/*",
        lambda route: route.fulfill(
            body=f"<p>{needs if 'needs' in route.request.url else 'Jobs near your location'}</p>",
            content_type="text/html",
        ),
    )
    refuse_questions(context)
    assert not context.pages
    page = context.new_page()
    page.goto("https://jobs.example.com/")
    assert page.evaluate(ASK) == "refused"  # at once, so no question stays open
    assert page.evaluate(STATE, "notifications") == "denied"
    assert not give_location(page)
    page.goto("https://needs.example.com/")
    assert page.evaluate(ASK) == "refused"
    assert give_location(page)
    assert "in this window only" in capsys.readouterr().out
    assert page.evaluate(STATE, "geolocation") == "granted"
    assert not give_location(page)  # once is enough
    page.goto("https://jobs.example.com/")
    assert page.evaluate(ASK) == "refused"
    context.close()
    fresh = browser.new_context()
    fresh.route("**/*", lambda route: route.fulfill(body="x", content_type="text/html"))
    refuse_questions(fresh)
    page = fresh.new_page()
    page.goto("https://needs.example.com/")
    assert page.evaluate(ASK) == "refused"
    fresh.close()
