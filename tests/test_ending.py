"""How applications end, on made-up pages worded like the real ones."""

import contextlib
from collections.abc import Callable
from typing import Any

import pytest
from playwright.sync_api import Browser, Error, Page

from job_copilot.automation import ending
from job_copilot.automation.assistant import go_to_form, open_company_page
from job_copilot.automation.ending import (
    ApplicationEndedError,
    Ending,
    How,
    Watch,
    lost_job,
    page_ending,
)
from job_copilot.automation.form_reader import read_form

URL = "https://jobs.lever.co/acme/1/apply"
FORM = "<h1>Apply</h1><label>Name <input></label><label>Email <input></label>"


def is_sent(watch: Watch) -> bool:
    found = watch.look()
    return found is not None and found.how is How.SENT


CONFIRMATIONS = [
    "Thank you for applying.",
    "Thank you for applying, we will be in touch if your profile fits.",
    "Thanks for completing your application",
    "Your application is complete.",
    "We've got your application!",
    "You have already applied for this job.",
    "Your response has been recorded.",
    "Thanks for your application!",
    "Application submitted!",
    "Your application was sent to Acme!",
    "Your application has been successfully submitted.",
    "Success. We\u2019ve received your application",
    "You have successfully applied to 'AI Engineer'",
    "Applied successfully",
]


def test_confirmations_are_noticed(site: Callable[..., Page]) -> None:
    page = site({URL: FORM})
    for text in CONFIRMATIONS:
        page.set_content(FORM)
        check = Watch(page)
        assert check.look() is None
        page.set_content(f"<p>{text}</p>")
        assert is_sent(check), text


NO_CONFIRMATIONS = [
    "Once your application has been submitted, it cannot be changed.",
    "You will get an email after your application was received.",
    "Only applications submitted here are read.",
    "How do I know that my application has been received?",
    "Your application is 80% complete",
    "Applied Materials",
    "You have applied your technical knowledge in projects",
    "Thank you for your interest in Acme.",
    "",
]


def test_other_words_are_no_confirmation(site: Callable[..., Page]) -> None:
    page = site({URL: FORM})
    for text in NO_CONFIRMATIONS:
        page.set_content(FORM)
        check = Watch(page)
        page.set_content(f"<p>{text}</p>")
        assert check.look() is None, text


def test_a_form_that_is_still_there_was_not_sent(site: Callable[..., Page]) -> None:
    page = site({URL: FORM})
    check = Watch(page)
    page.set_content(f"<p>Resume submitted successfully</p>{FORM}")
    assert check.look() is None


def test_words_that_were_there_before_say_nothing(site: Callable[..., Page]) -> None:
    line = "<p>You have applied to 2 jobs here</p>"
    page = site({URL: line + FORM})
    check = Watch(page)
    page.set_content(line)
    assert check.look() is None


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
    check = Watch(page)
    page.goto(address)
    assert is_sent(check)


def test_a_page_that_the_browser_could_not_open_is_noticed(site: Callable[..., Page]) -> None:
    page = site({URL: FORM})
    watch = Watch(page)
    with contextlib.suppress(Error):
        page.goto("https://elsewhere.example/submit")  # blocked, as if the connection was lost
    page.wait_for_url("chrome-error://**")
    assert watch.look() == Ending(How.BROKEN, "The page could not be opened")
    assert read_form(page) == []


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
    check = Watch(page)
    page.evaluate("url => { document.querySelector('iframe').src = url }", done)
    page.wait_for_timeout(300)
    assert is_sent(check)


def test_a_closed_page_is_not_a_sent_one(site: Callable[..., Page]) -> None:
    page = site({URL: FORM})
    check = Watch(page)
    page.close()
    assert check.look() is None


CLOSED = [
    "This role is no longer accepting applications as it has been filled or closed. However, we"
    " encourage you to explore other opportunities.",
    "This job is no longer available.",
    "The job you are looking for is no longer open.",
    "Sorry, this position has been filled.",
    "You can\u2019t view this job because it's not available at this time.",
    "This job posting has expired",
    "The requisition you requested is closed",
    "We are not currently accepting applications for this role",
    "Applications are now closed.",
    "Application closed",
    "The application deadline has passed",
    "Job not found",
    "The job you requested was not found.",
    "This vacancy no longer exists",
    "We couldn\u2019t find that job",
    "The page you are looking for doesn\u2019t exist.",
    "404",
    "404 - Page not found",
    "404 | Acme",
    "Oops! We can't find the page you were looking for",
    "No job listings open at the moment",
    "There are currently no open roles. Come back later!",
    "We have no open positions right now",
]


def test_a_closed_job_is_noticed(site: Callable[..., Page]) -> None:
    page = site({URL: FORM})
    for text in CLOSED:
        page.set_content(f"<h1>Acme</h1><p>{text}</p><label>Search jobs <input></label>")
        found = page_ending(page)
        assert found is not None, text
        assert found.how is How.CLOSED


OPEN = [
    "If this position has been filled, we will tell you.",
    "Jobs that are no longer available are removed from this list",
    "The role is open until it is filled",
    "This position is closed to agencies",
    "This job may have been filled",
    "You will work on 404 pages and on a role model",
    "Some pages may not be found",
    "If there are no open roles for you at the moment, write to us",
    "There are no similar jobs at the moment",
    "There are no fixed positions in our team",
    "Apply before the application window closes",
    "Your role is filled with exciting challenges",
    "Room 404 is on the fourth floor",
    "404 open jobs",
    "$500,000 - $850,000 USD",
    "500+ employees",
    "503 people like this",
]


def test_other_words_do_not_close_a_job(site: Callable[..., Page]) -> None:
    page = site({URL: FORM})
    for text in OPEN:
        page.set_content(f"<p>{text}</p>")
        assert page_ending(page) is None, text


FAILED = [
    ("Your application could not be submitted.", How.REFUSED),
    ("Your application was not submitted. Please correct the errors.", How.REFUSED),
    ("We were unable to process your application at this time", How.REFUSED),
    ("You are not eligible to apply for this job", How.REFUSED),
    ("You cannot reapply within 90 days", How.REFUSED),
    ("You have reached the maximum number of active applications", How.REFUSED),
    ("Something went wrong. Please try again later.", How.BROKEN),
    ("502 Bad Gateway", How.BROKEN),
    ("500", How.BROKEN),
    ("Error 503: Service Unavailable", How.BROKEN),
    ("Our careers site is under maintenance", How.BROKEN),
    ("An unexpected error has occurred", How.BROKEN),
]


def test_a_failed_application_is_noticed(site: Callable[..., Page]) -> None:
    page = site({URL: FORM})
    for text, how in FAILED:
        page.set_content(FORM)
        watch = Watch(page)
        page.set_content(f"<p>{text}</p><input placeholder='Search jobs'>")
        found = watch.look()
        assert found is not None, text
        assert (found.how, watch.ending) == (how, found)


NOT_LET_IN = [
    # Cloudflare, as on BairesDev's page
    "<title>Attention Required! | Cloudflare</title><h1>Sorry, you have been blocked</h1>"
    "<h2>You are unable to access acme.example</h2><h2>Why have I been blocked?</h2>",
    "<h1>Error 1009</h1><p>Access denied</p><p>The owner of this website (acme.example) has "
    "banned the country or region your IP address is in (IN) from accessing this website.</p>",
    "<title>Access Denied</title><h1>Access Denied</h1>You don't have permission to access "
    '"http://careers.acme.example/job/1" on this server.<p>Reference #18.9f2c</p>',
    "<h1>403 ERROR</h1><h2>The request could not be satisfied.</h2><p>Request blocked.</p>",
    "<p>The Amazon CloudFront distribution is configured to block access from your country.</p>",
    "<center><h1>403 Forbidden</h1></center><hr><center>nginx</center>",
    "<p>Your access to this site has been limited by the site owner</p>",
    "<p>Your IP address has been blocked.</p>",
]


def test_a_site_that_shuts_the_door_is_noticed(site: Callable[..., Page]) -> None:
    page = site({URL: FORM})
    for text in NOT_LET_IN:
        page.set_content(FORM)
        watch = Watch(page)
        page.set_content(text)
        found = watch.look()
        assert found is not None and found.how is How.BLOCKED, text


LET_IN = [
    # Here the user can do something about it.
    "<h1>Access denied</h1><p>Complete the security check to go on.</p>",
    "<h1>Access to this page has been denied</h1><p>Press &amp; Hold to confirm you are human</p>",
    "<h1>Access denied</h1><iframe src='https://newassets.hcaptcha.com/x'></iframe>",
    "<h1>Access denied</h1><label>Email <input></label>",
    "<h1>Too many requests</h1><p>Try again in a minute.</p>",
    # A job about it
    f"<h1>Security Engineer</h1><p>Find out why your IP was blocked.</p>{'<p>Rules</p>' * 500}",
    "<p>If you have been blocked, write to us.</p>",
    "<p>You know why access is denied and requests are blocked.</p>",
]


def test_a_check_or_a_job_about_it_is_no_shut_door(site: Callable[..., Page]) -> None:
    page = site({URL: FORM, "https://newassets.hcaptcha.com/x": "<p>I am human</p>"})
    for text in LET_IN:
        page.set_content(text)
        assert page_ending(page) is None, text


def test_an_error_beside_the_form_is_for_the_user(site: Callable[..., Page]) -> None:
    page = site({URL: FORM})
    watch = Watch(page)
    page.set_content(f"<p>Something went wrong</p>{FORM}")
    assert watch.look() is None
    page.set_content(f"<p>Your application was not submitted. Correct the errors.</p>{FORM}")
    assert watch.look() is None
    login = "<label>Email <input></label><label>Password <input type=password></label>"
    page.set_content(f"<p>An error has occurred</p>{login}")
    assert watch.look() is None


def test_an_error_has_to_stay_for_a_while(
    site: Callable[..., Page], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(ending.STEADY_SECONDS, How.BROKEN, 0.3)
    page = site({URL: FORM})
    watch = Watch(page)
    page.set_content("<p>Something went wrong</p>")
    assert watch.look() is None
    page.set_content("<p>One moment</p>")
    page.wait_for_timeout(350)
    assert watch.look() is None
    page.set_content("<p>Something went wrong</p>")
    assert watch.look() is None
    page.wait_for_timeout(350)
    assert watch.look() == Ending(How.BROKEN, "Something went wrong")


@pytest.mark.parametrize(
    ("status", "text", "how"),
    [
        (404, "Search our jobs", How.CLOSED),
        (410, "", How.CLOSED),
        (500, "Oops", How.BROKEN),
        (503, "", How.BROKEN),
        (400, "Exception occurred", How.BROKEN),
        (200, "This job is no longer available.", How.CLOSED),
        (200, "Apply now", None),
        (404, FORM + "<label>Phone <input></label>", None),  # it works all the same
    ],
)
def test_the_answer_of_the_site_counts(
    browser: Browser, status: int, text: str, how: How | None
) -> None:
    page = browser.new_page()
    answer: dict[str, Any] = {"status": status, "body": text, "content_type": "text/html"}
    page.route(URL, lambda route: route.fulfill(**answer))
    page.goto(URL)
    found = page_ending(page)
    assert (found.how if found else None) == how
    page.close()


FILTERS = "<label>Search <input></label><label>Department <select><option>All</select></label>"
JOB = "https://www.acme.example/in-en/careers/jobdetails?id=ATCI-5988856-S20&src=NAUKRI"


def test_filters_of_a_list_are_no_application(site: Callable[..., Page]) -> None:
    filters = f"{FILTERS}<label>Office <select><option>All</select></label>"
    page = site({URL: f"<p>The job you are looking for is no longer open.</p>{filters}"})
    assert page_ending(page) == Ending(How.CLOSED, "The job you are looking for is no longer open")
    page.set_content(f"<p>This job is closed.</p>{filters}<label>Your name <input></label>")
    assert page_ending(page) is None
    newsletter = "<label>Work email <input></label>"
    page.set_content(f"<p>This job is closed.</p>{newsletter}{filters}")
    assert page_ending(page) == Ending(How.CLOSED, "This job is closed")


BOARD = "https://job-boards.greenhouse.io/embed/job_board?for=acme&error=true"


def test_an_embedded_board_can_say_that_the_job_is_closed(site: Callable[..., Page]) -> None:
    """Whatever the company's own page asks around it, such as a resume for later."""
    page = site(
        {
            URL: f"<label>Resume <input type=file></label><iframe src='{BOARD}'></iframe>",
            BOARD: f"<p>The job you are looking for is no longer open.</p>{FILTERS}",
        }
    )
    page.wait_for_timeout(200)
    assert page_ending(page) == Ending(How.CLOSED, "The job you are looking for is no longer open")


@pytest.mark.parametrize(
    ("frame", "is_lost"),
    [
        ("https://jobs.ashbyhq.com/acme?embed=js", True),
        ("https://jobs.ashbyhq.com/acme/7b9852d3-9aaf?embed=js", False),
        ("https://ads.example/acme", False),
    ],
)
def test_an_embedded_list_in_place_of_the_job_means_that_it_is_gone(
    site: Callable[..., Page], frame: str, is_lost: bool
) -> None:
    asked = "https://acme.example/careers?ashby_jid=7b9852d3-9aaf"
    page = site({asked: f"<h1>Careers</h1><iframe src='{frame}'></iframe>", frame: FILTERS})
    page.wait_for_timeout(200)
    assert (lost_job(page, asked) is not None) is is_lost


def test_an_embedded_list_can_appear_late(site: Callable[..., Page]) -> None:
    asked = "https://acme.example/careers?ashby_jid=7b9852d3-9aaf"
    board = "https://jobs.ashbyhq.com/acme?embed=js"
    show = f"document.body.innerHTML += `<iframe src='{board}'></iframe>`"
    late = f"<h1>Careers</h1><script>setTimeout(() => {{ {show} }}, 150)</script>"
    page = site({asked: late, board: FILTERS})
    with pytest.raises(ApplicationEndedError, match="other jobs"):
        open_company_page(page.context, asked)


@pytest.mark.parametrize(
    ("shown", "text", "is_lost"),
    [
        ("https://acme.example/jobs", "Open positions", True),
        ("https://careers.acme.example/", "Data Analyst", True),
        ("https://acme.example/jobs", "Team Data<br>Senior Rust Engineer - Data<br>Pune", False),
        ("https://acme.example/jobs/open?role=rust-engineer", "Open positions", False),
        ("https://other.example/", "Open positions", False),
        ("https://acme.example/login", "Open positions", False),
    ],
)
def test_a_list_counts_for_links_without_a_number_too(
    site: Callable[..., Page], shown: str, text: str, is_lost: bool
) -> None:
    page = site({shown: f"<p>{text}</p>"})
    found = lost_job(page, "https://acme.example/jobs/rust-engineer")
    assert (found is not None) is is_lost
    assert lost_job(page, "https://acme.example/about/our-team") is None


@pytest.mark.parametrize(
    ("asked", "shown", "is_lost"),
    [
        (JOB, "https://www.acme.example/in-en/careers/jobsearch", True),
        (
            "https://boards.example/acme/jobs/1111111",
            "https://boards.example/acme?error=true",
            True,
        ),
        ("https://acme.example/careers/job/77", "https://acme.example/careers/", True),
        ("https://acme.example/job/77", "https://acme.example/", True),
        ("https://acme.example/careers/5f2b1267-f692", "https://jobs.ashbyhq.com/Acme", True),
        ("https://acme.example/careers/5f2b1267-f692", "https://jobs.ashbyhq.com/Acme/9a", False),
        ("https://grnh.se/0572f98b", "https://job-boards.greenhouse.io/a?gh_src=0572f98b", False),
        (JOB, JOB, False),
        (JOB, "https://www.acme.example/login", False),
        (JOB, "https://www.acme.example/careers?job=5988856", False),
        ("https://acme.example/go/7712", "https://acme.wd1.myworkdayjobs.com/en/job/AI_R-9", False),
        ("https://acme.example/apply?utm_campaign=2026", "https://acme.example/careers", False),
        ("https://acme.example/apply", "https://acme.example/careers", False),
    ],
)
def test_a_list_in_place_of_the_job_means_that_it_is_gone(
    site: Callable[..., Page], asked: str, shown: str, is_lost: bool
) -> None:
    assert (lost_job(site({shown: FILTERS}), asked) is not None) is is_lost


def test_a_portal_shows_other_jobs_too(site: Callable[..., Page]) -> None:
    page = site(
        {"https://www.linkedin.com/jobs/view/1/": "<p>No longer accepting applications</p>"}
    )
    assert page_ending(page) is None


def test_the_buttons_of_other_jobs_are_left_alone(site: Callable[..., Page]) -> None:
    closed = "<p>This job is no longer available</p><a href='/other'>Apply now</a>"
    page = site({URL: closed, "https://jobs.lever.co/other": FORM})
    assert not go_to_form(page.context)
    assert page.url == URL


SENDS = """<form onsubmit="event.preventDefault(); fetch('%s', {method: 'POST'})
  .then(() => { history.pushState(0, 0, '%s'); document.body.innerHTML = '%s'; })">
  <label>Name <input></label><label>Email <input></label><button>Send</button></form>"""


@pytest.mark.parametrize(
    ("to", "then", "shown", "sent"),
    [
        ("/api/applications/submit", "/home", "<p>What happens next</p>", True),
        ("/api/applications/submit", "/success", "<p>Jobs for you</p>", True),
        ("/api/other", "/success", "<p>Congratulations</p>", True),
        ("/api/applications/submit", "/home", "<p>Jobs for you</p>", False),  # one sign only
        ("/api/applications/draft", "/home", "<p>Next steps</p>", False),
        ("/api/other", "/home", "<p>Thank you</p>", False),
        # The last look at all answers, with words from the resume.
        ("/api/applications/save", "/done", "<p>Successfully led it</p><button>Submit", False),
        # Something is still asked, so it may be a step on the way.
        ("/api/applications/submit", "/success", "<p>Thanks</p><input>", False),
    ],
)
def test_two_weak_signs_are_enough_once_the_form_is_gone(
    site: Callable[..., Page], to: str, then: str, shown: str, sent: bool
) -> None:
    server = "https://jobs.lever.co"
    page = site({URL: SENDS % (to, then, shown), f"{server}{to}": "{}"})
    watch = Watch(page)
    assert watch.look() is None
    page.get_by_role("button", name="Send").click()
    page.wait_for_timeout(300)
    assert is_sent(watch) == sent


def test_an_upload_on_the_way_is_no_application(site: Callable[..., Page]) -> None:
    page = site({URL: FORM})
    watch = Watch(page)
    page.set_content("<p>Resume submitted successfully</p><label>Cover letter <input type=file>")
    assert watch.look() is None


def test_a_new_account_is_no_application(site: Callable[..., Page]) -> None:
    page = site({URL: "<label>Password <input type=password></label>"})
    watch = Watch(page, can_be_sent=False)
    page.set_content("<p>Thank you. You registered successfully. Application received</p>")
    assert watch.look() is None
    page.set_content("<p>This job is no longer available</p>")
    assert watch.look() == Ending(How.CLOSED, "This job is no longer available")


def test_a_message_in_a_new_tab_counts(site: Callable[..., Page]) -> None:
    done = "https://jobs.lever.co/done"
    page = site({URL: FORM, done: "<p>Application submitted</p>"})
    watch = Watch(page)
    with page.expect_popup() as opened:
        page.evaluate("url => { window.open(url) }", done)
    opened.value.wait_for_load_state()
    assert watch.look() is None  # the form is still there
    page.set_content("")
    assert is_sent(watch)


def test_other_tabs_have_their_own_application(site: Callable[..., Page]) -> None:
    done = "https://jobs.lever.co/done"
    page = site({URL: FORM, done: "<p>Application submitted</p>"})
    watch = Watch(page)
    page.context.new_page().goto(done)
    page.set_content("<p>One moment</p>")
    assert watch.look() is None


def test_a_closed_page_beside_the_form_says_nothing(site: Callable[..., Page]) -> None:
    policy = "https://jobs.lever.co/policy"
    page = site({URL: FORM, policy: "<p>404 Page not found</p>"})
    watch = Watch(page)
    with page.expect_popup() as opened:
        page.evaluate("url => { window.open(url) }", policy)
    opened.value.wait_for_load_state()
    assert watch.look() is None


def test_a_portals_button_can_change_to_applied(site: Callable[..., Page]) -> None:
    link = "https://www.hirist.com/j/ai-engineer-1"
    page = site({link: "<button>Apply</button><nav>Saved</nav>"})
    watch = Watch(page)
    assert watch.look() is None
    # Another job on the page, to which the user applied earlier.
    page.set_content("<button>Apply</button><aside><p>Data Analyst</p><p>Applied</p></aside>")
    assert watch.look() is None
    page.set_content("<button>Applied</button><nav>Saved</nav>")
    assert is_sent(watch)


def test_an_email_can_tell_it_once_the_form_is_gone(site: Callable[..., Page]) -> None:
    looks: list[int] = []

    def look() -> Ending | None:
        looks.append(1)
        return Ending(How.SENT, "Acme wrote: Thank you") if len(looks) > 1 else None

    page = site({URL: FORM})
    watch = Watch(page)
    watch.look_in_mail = look
    assert watch.look() is None
    assert not looks  # the user is still writing
    page.close()
    assert watch.look() is None
    assert is_sent(watch)


def test_it_does_not_look_all_the_time(
    site: Callable[..., Page], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ending, "PAUSE_SECONDS", 0.3)
    page = site({URL: FORM})
    watch = Watch(page)
    assert watch.look() is None
    page.set_content("<p>Thank you for applying</p>")
    assert watch.look() is None
    page.wait_for_timeout(350)
    assert is_sent(watch)


def test_control_characters_are_left_out(site: Callable[..., Page]) -> None:
    page = site({URL: "<p id=text></p>"})
    page.evaluate("document.getElementById('text').textContent = 'This job is \\x1b[31mclosed'")
    found = page_ending(page)
    assert found is None or "\x1b" not in found.words
