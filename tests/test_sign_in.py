"""Logging in and signing up with the saved login, on pages built like the real ones."""

import contextlib
import itertools
import sqlite3
import time
from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import UTC, datetime

import pytest
from playwright.sync_api import Page

from job_copilot.automation import click_guard
from job_copilot.automation import sign_in as module
from job_copilot.automation.account_page import AccountForm, AccountPage, read_account_form
from job_copilot.automation.assistant import RunState, find_problem
from job_copilot.automation.click_guard import (
    UnsafeClickError,
    accept_terms,
    account_button,
    follow_account_link,
    send_account_form,
)
from job_copilot.automation.sign_in import SignIn
from job_copilot.core.answers import AnswerBook
from job_copilot.core.mailbox import Mail
from job_copilot.core.site_login import AccountState, SiteAccounts, SiteLogin
from tests.test_answers import CONTACT, PROFILE

HOST = "acme.wd1.myworkdayjobs.com"
URL = f"https://{HOST}/Careers/job/1/apply"
FORM = "<form onsubmit='return false'><label>First name <input id=first></label></form>"
PASSWORD = "made-up-Passw0rd!"  # noqa: S105

# Like Workday: a trap for bots, a second button over the real one, and pages without an address.
WORKDAY = """
<label hidden>Enter website. This input is for robots only <input name=website></label>
<div id=main></div>
<script>
  const accounts = %s, form = `%s`;
  window.sent = [];
  const over = (text, name) => `<div style="position:relative;display:inline-block">
    <button type=submit name=${name}>${text}</button>
    <div role=button aria-label="${text}" onclick="send('${name}')"
      style="position:absolute;inset:0">${text}</div></div>`;
  const main = document.getElementById('main');
  function show(page, message = '') {
    main.innerHTML = `<p role=alert>${message}</p>` + {
      up: `<h2>Create Account</h2><form onsubmit="return false">
        <label>Email Address* <input type=text autocomplete=email id=email></label>
        <label>Password* <input type=password autocomplete=new-password id=one></label>
        <label>Verify New Password* <input type=password autocomplete=new-password id=two></label>
        <label><input type=checkbox id=terms> Yes, I have read and consent to the Privacy
          Policy.</label>
        <label><input type=checkbox id=ads> Send me job alerts and privacy news</label>
        ${over('Create Account', 'up')}</form>
        <p>Already have an account? <button onclick="show('in')">Sign In</button></p>`,
      in: `<h2>Sign In</h2><form onsubmit="return false">
        <label>Email Address* <input type=text autocomplete=email id=email></label>
        <label>Password* <input type=password id=one></label>
        ${over('Sign In', 'in')}</form>
        <button onclick="show('up')">Create Account</button>`,
      choice: `<h1>Careers</h1><h2>Data Analyst</h2><h2>Sign In</h2>
        <div style="height:1500px">By selecting Social Sign-In, you consent to a lot.</div>
        <button type=button onclick="sent.push('google')">Sign in with Google</button>
        <button type=button onclick="sent.push('linkedin')">Sign in with LinkedIn</button>
        <button onclick="show('up')">Sign in with email</button>`,
      form,
    }[page];
  }
  function send(page) {
    const value = id => document.getElementById(id)?.value;
    window.sent.push(page);
    const [email, password] = [value('email'), value('one')];
    if (page === 'in')
      return accounts[email] === password ? show('form') : show('in', 'Wrong email or password');
    window.ticked = [document.getElementById('terms').checked,
      document.getElementById('ads').checked];
    if (!window.ticked[0]) return show('up', 'Accept the policy first');
    if (accounts[email]) return show('up', 'This email address is already in use');
    if (password !== value('two')) return show('up', 'The passwords differ');
    accounts[email] = password;
    show('%s', '%s');
  }
  show('%s');
</script>
"""


def workday(first: str = "up", account: str = "", then: str = "form", message: str = "") -> str:
    accounts = f'{{"asha@example.com": "{account}"}}' if account else "{}"
    return WORKDAY % (accounts, FORM, then, message, first)


def medline(account: str = "") -> str:
    """As seen on 2026-12-31: buttons that only say "Submit" to a screen reader, lie over the real
    ones, and a link to the sign-up below a login that is reached with "Sign in with email".
    """
    page = workday("choice", account)
    typed = "<input type=password%s id=one></label>"
    for old, new in (
        ('position:absolute;inset:0">${text}</div>', 'position:absolute;inset:0"></div>'),
        ('aria-label="${text}"', "aria-label=\"${name === 'in' ? 'Submit' : text}\""),
        ("show('up')\">Sign in with email", "show('in')\">Sign in with email"),
        ("<h2>Create Account</h2>", "<h3>Create Account</h3>"),
        ("<h2>Sign In</h2><form", "<h3>Sign In</h3><form"),
        (typed % "", typed % " autocomplete=current-password"),
        ("<label><input type=checkbox id=terms>", "<p>As the privacy statement says.</p>\\0"),
        ("Yes, I have read and consent to the Privacy\n          Policy.", "I Agree"),
    ):
        assert page.count(old) == 1, old
        page = page.replace(old, new.replace("\\0", old))
    return "<button onclick=\"show('choice')\">Sign In</button>" + page


class Inbox:
    def __init__(self, *mails: Mail) -> None:
        self.mails = list(mails)
        self.asked: list[datetime] = []

    def since(self, moment: datetime) -> list[Mail]:
        self.asked.append(moment)
        return self.mails


def mail(text: str, sender: str = "acme@myworkday.com", *links: str) -> Mail:
    return Mail(text, "", sender, "Your account", text, datetime.now(UTC), links=links)


type Make = Callable[..., SignIn]


@pytest.fixture
def make(db: sqlite3.Connection, monkeypatch: pytest.MonkeyPatch) -> Make:
    monkeypatch.setattr(module, "ANSWER_WAIT_SECONDS", 2)
    monkeypatch.setattr(module, "FORM_WAIT_SECONDS", 0.5)
    monkeypatch.setattr(module, "BUTTON_WAIT_SECONDS", 1.5)
    monkeypatch.setattr(module, "MAIL_WAIT_SECONDS", 0.5)
    monkeypatch.setattr(module, "CODE_CHECK_SECONDS", 1)
    monkeypatch.setattr(module, "MAIL_PAUSE_MS", 100)
    monkeypatch.setattr(module, "LOOK_MS", 50)
    monkeypatch.setattr(click_guard, "CLICK_WAIT_MS", 500)

    def build(
        inbox: Inbox | None = None,
        *,
        creates: bool = True,
        asks: bool = True,
        allowed: Callable[[str], bool] = lambda _: False,
        said: list[str] | None = None,
        email: str = "asha@example.com",
        may_use_mail: Callable[[str], bool] = lambda _: False,
        noted: list[str] | None = None,
    ) -> SignIn:
        @contextlib.contextmanager
        def open_mail() -> Iterator[Inbox]:
            assert inbox
            yield inbox

        return SignIn(
            SiteLogin(email, PASSWORD, creates_accounts=creates, asks_first=asks),
            SiteAccounts(db),
            AnswerBook(db, CONTACT, PROFILE),
            allowed,
            open_mail if inbox else None,
            (said if said is not None else []).append,
            company="Acme",
            may_use_mail=may_use_mail,
            note=(noted if noted is not None else []).append,
        )

    return build


@pytest.fixture
def accounts(db: sqlite3.Connection) -> SiteAccounts:
    return SiteAccounts(db)


def test_an_account_is_created_where_there_is_none(
    site: Callable[..., Page], make: Make, accounts: SiteAccounts
) -> None:
    page, said = site({URL: workday()}), list[str]()
    assert make(said=said)(page.context)
    assert page.locator("#first").is_visible()
    assert page.evaluate("[sent, ticked]") == [["up"], [True, False]]  # no adverts
    assert page.locator("[name=website]").input_value() == ""
    assert accounts.state(HOST) is AccountState.CREATED
    assert said == [f"Created an account at {HOST}."]


def test_the_way_by_email_is_taken_where_a_page_only_offers_ways_to_log_in(
    site: Callable[..., Page], make: Make
) -> None:
    """Medline's Workday has nothing to fill in there, and the button is below what is shown."""
    page = site({URL: workday(first="choice")})
    assert find_problem(page) is RunState.PAUSED_LOGIN
    assert make()(page.context)
    assert page.evaluate("sent") == ["up"]
    assert page.locator("#first").is_visible()


def test_a_login_with_a_link_to_the_sign_up_is_told_apart_from_it(
    site: Callable[..., Page], make: Make, accounts: SiteAccounts
) -> None:
    """At Medline the login was typed, and then the link below it pressed in place of its button."""
    page = site({URL: medline()})
    assert make()(page.context)
    assert page.evaluate("sent") == ["in", "up"]
    assert page.evaluate("ticked") == [True, False]
    assert page.locator("#first").is_visible()
    assert accounts.state(HOST) is AccountState.CREATED


def test_a_new_account_is_logged_in_where_the_site_asks_for_it(
    site: Callable[..., Page], make: Make, accounts: SiteAccounts
) -> None:
    """After a first login that failed, since there was no account yet."""
    page = site({URL: medline().replace("show('form', '');", "show('choice', '');")})
    assert make()(page.context)
    assert page.evaluate("sent") == ["in", "up", "in"]
    assert accounts.state(HOST) is AccountState.CREATED


def test_the_question_whether_one_has_an_account_is_no_answer(
    site: Callable[..., Page], make: Make
) -> None:
    """Every sign-up page asks "Already have an account?", also when it refuses something else."""
    refuses = "if (true) return show('up', 'The password is too common');"
    page = site({URL: workday().replace("if (accounts[email])", refuses + " if (0)")})
    said: list[str] = []
    assert not make(said=said)(page.context)
    assert page.evaluate("sent") == ["up"]
    assert "The password is too common" in said[-1]


def test_a_second_choice_of_ways_to_log_in_is_passed_too(
    site: Callable[..., Page], make: Make
) -> None:
    page_again = medline(PASSWORD).replace("<button onclick=\"show('in')\">Sign In</button>", "")
    page = site({URL: page_again.replace("show('choice');", "show('up');")})
    assert make()(page.context)
    assert page.evaluate("sent") == ["up", "in"]


def test_a_sign_up_before_hidden_later_steps_is_a_login(site: Callable[..., Page]) -> None:
    """Milestone's Taleo has all steps in the page, and shows only the first one."""
    first = "<label>Email <input type=email></label><label>Password <input type=password></label>"
    later = "<div hidden><div><label>Resume <input type=file></label></div></div>"
    assert find_problem(site({URL: f"<h1>Register</h1>{first}{later}"})) is RunState.PAUSED_LOGIN


BY_EMAIL = "<button type=button>Sign in with email</button>"


@pytest.mark.parametrize(
    "html",
    [
        f"<h1>Data Analyst</h1><p>The advert</p><a href=/apply>Apply now</a>{BY_EMAIL}",
        f"<h1>Login Systems Engineer</h1><p>The advert</p>{BY_EMAIL}",
        "<h1>Sign in</h1><button type=button>Sign in with Google</button>",  # nothing it may press
        # After the login the way to it can still be there, beside the application.
        f"<h2>Log in to apply</h2><label>First name <input></label>{BY_EMAIL}",
    ],
)
def test_other_pages_with_a_way_to_log_in_are_no_login(
    site: Callable[..., Page], html: str
) -> None:
    assert find_problem(site({URL: html})) is None


def test_a_known_account_is_logged_in_even_if_the_sign_up_comes_first(
    site: Callable[..., Page], make: Make, accounts: SiteAccounts
) -> None:
    accounts.record(HOST, "asha@example.com", AccountState.CREATED)
    page = site({URL: workday(account=PASSWORD)})
    assert make()(page.context)
    assert page.evaluate("sent") == ["in"]


def test_it_logs_in_when_the_site_says_that_there_is_an_account(
    site: Callable[..., Page], make: Make, accounts: SiteAccounts
) -> None:
    page = site({URL: workday(account=PASSWORD)})
    assert make()(page.context)
    assert page.evaluate("sent") == ["up", "in"]
    assert accounts.state(HOST) is AccountState.USED


def test_it_signs_up_when_the_login_is_not_known(
    site: Callable[..., Page], make: Make, accounts: SiteAccounts
) -> None:
    page = site({URL: workday("in")})
    assert make()(page.context)
    assert page.evaluate("sent") == ["in", "up"]
    assert accounts.state(HOST) is AccountState.CREATED


# Like SuccessFactors: the email address twice, and a window with the privacy statement.
SUCCESS_FACTORS = f"""
<div id=main><form onsubmit="return false"><label>Email Address: <input id=e1></label>
<label>Password: <input type=password></label><button>Sign In</button></form>
<a href="#" onclick="main.hidden = true; up.hidden = false">Create an account</a></div>
<form id=up hidden onsubmit="return false">
<label>Email Address: <input id=mail1></label><label>Retype Email Address: <input id=mail2></label>
<label>Choose Password: <input type=password id=p1></label>
<label>Retype Password: <input type=password id=p2></label>
<label>First Name: <input id=name1></label>
<label>Country/Region of Residence: <select id=country><option value="">- Select -</option>
<option>Albania</option><option>India</option></select></label>
<label><input type=checkbox id=ads> Hear more about career opportunities</label>
<a role=button tabindex=0 onclick="if (country.value) terms.hidden = false">
  Read and accept the data privacy statement.</a>
<button onclick="if (terms.dataset.yes && mail1.value === mail2.value) {{
  window.made = mail1.value; up.hidden = true; after.hidden = false }}">Create Account</button>
</form>
<div id=terms role=dialog hidden><p>Data Privacy Consent Statement</p>
<button type=button onclick="terms.dataset.yes = 1; terms.hidden = true">Accept</button>
<button type=button onclick="terms.hidden = true">Decline</button></div>
<div id=after hidden>{FORM}</div>"""


def test_a_privacy_statement_in_a_window_is_accepted_for_a_new_account(
    site: Callable[..., Page], make: Make
) -> None:
    page = site({URL: SUCCESS_FACTORS})
    assert make(email="login@example.com")(page.context)
    assert page.evaluate("[made, country.value, ads.checked]") == [
        "login@example.com",
        "India",
        False,
    ]


def test_a_privacy_statement_that_does_not_open_is_left_to_the_user(
    site: Callable[..., Page], make: Make, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(click_guard, "WINDOW_WAIT_MS", 300)
    page = site({URL: SUCCESS_FACTORS.replace("terms.hidden = false", "0")})
    said: list[str] = []
    assert not make(said=said)(page.context)
    assert not page.evaluate("window.made")
    assert "privacy statement" in said[-1]


def test_another_password_is_tried_once_and_then_left_to_the_user(
    site: Callable[..., Page], make: Make, accounts: SiteAccounts
) -> None:
    page, said = site({URL: workday("in", account="another")}), list[str]()
    sign_in = make(said=said)
    assert not sign_in(page.context)
    assert page.evaluate("sent") == ["in", "up"]
    assert "did not accept your saved login" in said[-1]
    assert not sign_in(page.context)
    assert page.evaluate("sent") == ["in", "up"]  # never again and again, which locks accounts
    assert accounts.state(HOST) is AccountState.REFUSED
    # Not with the next job or on the next day either, until the user saves the login again.
    page.goto(URL)
    assert not make(said=said)(page.context)
    assert page.evaluate("sent") == []
    assert "before" in said[-1]
    accounts.try_again()
    assert not make(said=said)(page.context)
    assert page.evaluate("sent") == ["in", "up"]


def test_no_account_is_created_unless_the_user_allowed_it(
    site: Callable[..., Page], make: Make
) -> None:
    page = site({URL: workday()})
    assert not make(creates=False)(page.context)
    # It looked for an account first, and stops there.
    assert page.evaluate("sent") == ["in"]
    assert page.evaluate("window.ticked") is None


def test_a_new_account_is_confirmed_with_the_link_in_the_email(
    site: Callable[..., Page], make: Make
) -> None:
    link = f"https://{HOST}/Careers/activate/abc"
    waiting = "Please verify your email address. We sent you a link."
    page = site(
        {
            URL: workday(then="in", message=waiting),
            link: "<script>localStorage.setItem('confirmed', 1)</script>Thank you",
        }
    )
    # The page forgets its accounts when it is loaded again, so a real one is imitated here.
    page.context.add_init_script(
        "window.addEventListener('DOMContentLoaded', () => {"
        " if (localStorage.getItem('confirmed')) {"
        f" accounts['asha@example.com'] = '{PASSWORD}'; show('in'); }} }})"
    )
    inbox = Inbox(mail("Verify your account", "x@evil.example", link))
    said: list[str] = []
    assert not make(inbox, said=said)(page.context)
    assert any("certain" in line for line in said)

    page.goto(URL)
    inbox.mails.append(mail("Please verify your account", "acme@myworkday.com", link))
    assert make(inbox)(page.context)
    assert page.locator("#first").is_visible()
    assert page.context.pages[-1] == page


CODE = """
<h1>Confirm</h1><p>We sent a 6-digit code to a***@example.com</p>
<form onsubmit="event.preventDefault(); window.typed =
  [...document.querySelectorAll('input')].map(i => i.value).join('');
  if (window.typed === '482913') document.body.innerHTML = window.form; else
  document.querySelector('h1').innerText = 'Wrong code';">%s<button>%s</button></form>
<script>window.form = `%s`</script>
"""
BOXES = "".join(f"<input maxlength=1 aria-label='Digit {n}'>" for n in range(1, 7))
OWN = "https://careers.acme.example/login"
OWN_FORM = "https://careers.acme.example/apply"
# Anybody can have such an address.
ODD = "https://acme-careers.example/login"
ORACLE = "https://acme.fa.us2.oraclecloud.com/hcmUI/apply/email"
START = """
<h1>Apply</h1><form onsubmit="event.preventDefault(); if (!terms.checked) return;
  document.body.innerHTML = window.next">
<label>Email Address <input type=email autocomplete=email></label>
<input name=honey-pot aria-label=honeypot style="position:absolute;left:-9999px">
<label><input type=checkbox id=terms required> I agree with the terms and conditions</label>
<button>Next</button></form><script>window.next = `%s`; window.form = `%s`</script>
"""


@pytest.mark.parametrize(
    ("fields", "label"),
    [
        (BOXES, "Verify"),
        ("<label>Verification code <input></label>", "Continue"),
        ("<input autocomplete=one-time-code>", "Submit"),
    ],
)
def test_the_code_comes_from_the_email(
    site: Callable[..., Page], make: Make, fields: str, label: str
) -> None:
    page = site({ORACLE: START % (CODE.split("<script>")[0] % (fields, label), FORM)})
    said: list[str] = []
    codes = [mail("Your code is 771204", "security-noreply@linkedin.com")]
    codes.append(mail("Your confirmation code is 482913", "no-reply@mail.cloud.oracle.com"))
    inbox = Inbox(*codes)
    assert make(inbox, said=said)(page.context)
    assert page.locator("#first").is_visible()
    assert page.evaluate("typed") == "482913"
    # Only emails that came after the page was asked for one.
    assert 0 < (datetime.now(UTC) - inbox.asked[0]).total_seconds() < 90
    assert "482913" not in " ".join(said)


# As Oracle draws them since 2026: nothing says that each box takes one character only.
ORACLE_BOXES = """<style>.pin { width: 58px; height: 58px; border-radius: 50%%; }</style>
<script>
  function trim(box) {
    box.value = box.value.replace(/[^0-9]/g, '').slice(0, 1);
    if (box.value) document.getElementById('pin-code-' + (+box.id.slice(9) + 1))?.focus();
  }
</script><fieldset>""" + "".join(
    f"<span><input class=pin type=text inputmode=numeric autocomplete=off pattern='[0-9]*'"
    f" id=pin-code-{n} aria-label='Enter verification code digit {n} of six.' oninput=trim(this)>"
    "</span>"
    for n in range(1, 7)
)
ORACLE_BOXES = ORACLE_BOXES.replace("%%", "%") + "</fieldset>"
SQUARE = "style='width:40px;height:44px'"
# Each box only takes what is typed on the keyboard, as some scripts do.
KEYS_ONLY = "".join(
    f"<input {SQUARE} maxlength=1 oninput=\"if (!window.typing) this.value = '';"
    " this.nextElementSibling?.focus?.()\" onkeydown='window.typing = true'>"
    for _ in range(6)
)


@pytest.mark.parametrize(
    "fields",
    [
        ORACLE_BOXES,
        "".join(f"<input {SQUARE} name=otp{n}>" for n in range(6)),
        # The first one takes a pasted code.
        f"<input {SQUARE} maxlength=6>" + f"<input {SQUARE} maxlength=1>" * 5,
        f"<input {SQUARE} type=number>" * 6,
        f"<input {SQUARE} type=password maxlength=1>" * 6,
        KEYS_ONLY,
        # One field that is not to be seen, with drawn boxes over it.
        "<div style='position:relative;width:300px;height:44px'><input inputmode=numeric"
        " autocomplete=one-time-code maxlength=6 style='position:absolute;inset:0;opacity:0'>"
        "<span>_ _ _ _ _ _</span></div>",
        ORACLE_BOXES + "<label><input type=checkbox> Keep me signed in</label>",
    ],
)
def test_every_kind_of_code_box_is_filled(
    site: Callable[..., Page], make: Make, fields: str
) -> None:
    code = CODE.replace(
        "querySelectorAll('input')", "querySelectorAll('input:not([type=checkbox])')"
    )
    page = site({ORACLE: code % (fields, "Verify", FORM)})
    form = read_account_form(page)
    assert form and form.kind is AccountPage.CODE
    assert find_problem(page) is RunState.PAUSED_LOGIN
    inbox = Inbox(mail("Your code is 482913", "no-reply@mail.cloud.oracle.com"))
    said, noted = list[str](), list[str]()
    assert make(inbox, said=said, noted=noted)(page.context), said
    assert page.locator("#first").is_visible()
    assert "482913" not in " ".join(said + noted)


@pytest.mark.parametrize(
    "page",
    [
        # Small boxes of an application that ask for something else.
        "<h1>Apply</h1><p>Hours per day</p>" + f"<input {SQUARE}>" * 5 + "<button>Next</button>",
        "<h1>Your code</h1>" + f"<input {SQUARE}>" * 6 + "<label>Resume <input type=file></label>",
        "<p>Enter the code</p>" + f"<input {SQUARE}>" * 6 + "<label>First name <input></label>",
    ],
)
def test_other_small_boxes_are_no_code(site: Callable[..., Page], page: str) -> None:
    assert read_account_form(site({ORACLE: page})) is None


@pytest.mark.parametrize("delay", [0, 700])
def test_a_cookie_notice_over_the_button_is_declined(
    site: Callable[..., Page], make: Make, delay: int
) -> None:
    """As at American Express, where it comes two seconds after the page."""
    notice = (
        "<div style='position:fixed;inset:0;background:white'><p>We use cookies to remember your"
        " preferences and to understand how you use this website.</p>"
        "<button onclick='window.all = true'>Accept All</button>"
        "<button onclick='this.parentElement.remove()'>Reject All</button></div>"
    )
    late = f"setTimeout(() => document.body.insertAdjacentHTML('beforeend', `{notice}`), {delay})"
    page = site({ORACLE: START % ("<p>Done</p>", FORM) + f"<script>{late}</script>"})
    assert make()(page.context)
    assert page.locator("body").inner_text().startswith("Done")  # a late one may lie over it
    assert page.evaluate("window.all") is None


def test_a_new_code_is_asked_for_after_a_wrong_one(site: Callable[..., Page], make: Make) -> None:
    again = "<a href='#' onclick='window.asked = true'>Send New Code</a>"
    page = site({ORACLE: CODE % (BOXES, "Verify", FORM) + again})
    oracle = "no-reply@mail.cloud.oracle.com"

    class Answers(Inbox):
        def since(self, moment: datetime) -> list[Mail]:
            if page.evaluate("window.asked"):
                self.mails.append(mail("Your code is 482913", oracle))
            return super().since(moment)

    assert make(Answers(mail("Your code is 111111", oracle)))(page.context)
    assert page.locator("#first").is_visible()


def test_boxes_that_come_back_for_a_moment_are_no_refusal(
    site: Callable[..., Page], make: Make, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Oracle shows them again between its progress bar and the next page."""
    monkeypatch.setattr(module, "CODE_CHECK_SECONDS", 5)
    slowly = """event.preventDefault(); const next = window.form, form = event.target;
      form.style.display = 'none'; setTimeout(() => { form.style.display = '';
      setTimeout(() => document.body.innerHTML = next, 200); }, 1200);"""
    page = site(
        {
            ORACLE: f'<h1>Confirm</h1><p>We sent a code to you</p><form onsubmit="{slowly}">{BOXES}'
            f"<button>Verify</button></form><a href='#' onclick='window.asked = true'>Send New Code"
            f"</a><script>window.form = `{FORM}`</script>"
        }
    )
    assert make(Inbox(mail("Your code is 482913", "no-reply@oracle.com")))(page.context)
    assert page.locator("#first").is_visible()
    assert page.evaluate("window.asked") is None


def test_a_new_code_is_asked_for_once_more_after_the_pause(
    site: Callable[..., Page], make: Make, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Oracle sends another one only after a minute. Until then its link just says so."""
    monkeypatch.setattr(module, "MAIL_WAIT_SECONDS", 6)
    monkeypatch.setattr(module, "ASK_AGAIN_SECONDS", 1)
    again = """<span id=again></span><script>
      let ready = false; const place = document.querySelector('#again');
      const show = () => { place.innerHTML = '<button type=button>Send New Code</button>';
        place.firstChild.onclick = () => { if (ready) window.asked = true;
          let left = 59; clearInterval(window.clock);
          window.clock = setInterval(() => window.asked || left > 47 ?
            place.innerText = `New code in 00:${left--} ${left % 2 ? 'Please wait' : ''}` : 0, 50);
          if (!window.asked) setTimeout(() => { clearInterval(window.clock); ready = true; show();
          }, 600); }; };
      show();</script>"""
    page = site({ORACLE: CODE % (BOXES, "Verify", FORM) + again})
    oracle = "no-reply@mail.cloud.oracle.com"

    class Answers(Inbox):
        def since(self, moment: datetime) -> list[Mail]:
            if page.evaluate("window.asked"):
                self.mails.append(mail("Your code is 482913", oracle))
            return super().since(moment)

    assert make(Answers(mail("Your code is 111111", oracle)))(page.context)
    assert page.locator("#first").is_visible()


@pytest.mark.parametrize("allows", [True, False])
def test_the_user_decides_about_a_code_from_an_unknown_sender(
    site: Callable[..., Page], make: Make, allows: bool
) -> None:
    page = site({OWN_FORM: CODE % (BOXES, "Verify", FORM)})
    asked: list[str] = []

    def may_use(description: str) -> bool:
        asked.append(description)
        return allows

    code = mail("Use the passcode 482913", "jobs@hiring-post.example")
    bank = mail("Your code is 771204", "no-reply@accounts.google.com")
    assert make(Inbox(code, bank), may_use_mail=may_use)(page.context) is allows
    assert len(asked) == 1  # and never about the user's own accounts
    assert "hiring-post.example" in asked[0]
    assert "482913" not in asked[0]


@pytest.mark.parametrize(
    ("address", "text"),
    [(ORACLE, "Use the passcode 482913"), (OWN_FORM, "Code for your Acme application: 482913")],
)
def test_a_code_that_fits_is_entered_without_asking(
    site: Callable[..., Page], make: Make, address: str, text: str
) -> None:
    page = site({address: CODE % (BOXES, "Verify", FORM)})

    def never(_: str) -> bool:
        raise AssertionError("asked")

    said: list[str] = []
    code = mail(text, "jobs@hiring-post.example")
    assert make(Inbox(code), may_use_mail=never, said=said)(page.context)
    assert "hiring-post.example" in " ".join(said)
    assert "482913" not in " ".join(said)


def test_what_was_not_understood_is_written_down_without_what_is_typed(
    site: Callable[..., Page], make: Make
) -> None:
    odd = "<p>Enter the code we sent</p><input id=odd value=secret-text><input id=more>"
    page, noted = site({ORACLE: odd}), list[str]()
    make(Inbox(), noted=noted)(page.context)
    assert "odd" in " ".join(noted)
    assert "secret-text" not in " ".join(noted)


def test_an_application_is_not_written_down_as_an_unknown_page(
    site: Callable[..., Page], make: Make
) -> None:
    text = "<p>We may send a verification code by SMS.</p>"
    page = site({ORACLE: f"{text}<label>Name <input></label><label>Resume <input type=file>"})
    noted = list[str]()
    make(Inbox(), noted=noted)(page.context)
    assert any("no form recognised" in line for line in noted)
    assert not any("unknown page" in line for line in noted)


# Like Microsoft's sign-up, which Accenture uses. The password only appears after the code.
STAGES = f"""
<div id=whole><form onsubmit="return false"><h1>Sign In Details</h1>
<ul><li><label>Email Address <input id=mail type=email></label>
<div id=enter hidden><label>Verification Code <input id=code></label></div>
<button type=button id=send onclick="window.steps = ['send']; send.hidden = true;
  enter.hidden = check.hidden = false">Send verification code</button>
<button type=button id=check hidden onclick="if (code.value !== '482913') return;
  steps.push('check'); enter.hidden = check.hidden = true; mail.disabled = true;
  secret.hidden = false">Verify code</button></li>
<li id=secret hidden><label>New Password <input type=password id=p1></label>
<label>Confirm New Password <input type=password id=p2></label></li>
<li><label>First Name <input id=name1></label></li>
<li><label>Country/Region <select id=country><option value="">Select an option</option>
<option>India</option></select></label></li></ul>
<button type=button onclick="if (!p1.value || p1.value !== p2.value) return; steps.push('create');
  window.made = [mail.value, name1.value, country.value];
  whole.hidden = true; after.hidden = false">Create</button>
<button type=button onclick="steps.push('cancel')">Cancel</button></form></div>
<div id=after hidden>{FORM}</div>"""


def test_a_sign_up_can_check_the_email_address_first(site: Callable[..., Page], make: Make) -> None:
    page = site({URL: STAGES})
    assert make(Inbox(mail("Your verification code is 482913")))(page.context)
    assert page.evaluate("steps") == ["send", "check", "create"]
    assert page.evaluate("made") == ["asha@example.com", "Asha", "India"]


# Like the first step of Virtusa's application (Phenom). The upload belongs to a later step.
OTP_FIRST = f"""
<h1>Associate (CREQ1)</h1><ol><li>Email Verification</li><li>Upload Resume</li></ol>
<div id=later hidden><div><input type=file><button type=button>Upload Resume</button></div></div>
<div id=whole><form onsubmit="event.preventDefault(); if (otp.value === '482913') {{
  steps.push('next'); whole.hidden = true; after.hidden = false; }}">
<div><label for=mail>Email Address</label><input id=mail name=email type=text>
<button type=button id=get onclick="window.steps = ['get ' + mail.value]; enter.hidden = false">
Get OTP</button></div>
<div id=enter hidden><label for=otp>Enter OTP</label><input id=otp type=text>%s</div>
<button type=submit>Next</button></form></div><div id=after hidden>{FORM}</div>"""
VERIFY = """<button type=button onclick="if (otp.value !== '482913') return;
  steps.push('verify'); enter.hidden = get.hidden = mail.disabled = true">Verify OTP</button>"""


@pytest.mark.parametrize(("more", "steps"), [("", ["next"]), (VERIFY, ["verify", "next"])])
def test_an_application_can_begin_with_a_code_to_the_email_address(
    site: Callable[..., Page], make: Make, more: str, steps: list[str]
) -> None:
    page = site({URL: OTP_FIRST % more})
    said, noted = list[str](), list[str]()
    make(Inbox(mail("Your OTP is 482913")), said=said, noted=noted)(page.context)
    assert page.evaluate("steps") == ["get asha@example.com", *steps], [said, noted]
    assert page.locator("#after").is_visible()


def test_a_countdown_to_the_next_code_does_not_hold_it_up(
    site: Callable[..., Page], make: Make, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(module, "ANSWER_WAIT_SECONDS", 30)
    ticks = """<p>Resend OTP in <b id=left>900</b> seconds</p>
<script>setInterval(() => left.innerText -= 1, 20)</script>"""
    page = site({URL: OTP_FIRST % ticks})
    began = time.monotonic()
    make(Inbox(mail("Your OTP is 482913")))(page.context)
    assert page.evaluate("steps") == ["get asha@example.com", "next"]
    assert time.monotonic() - began < 20


def test_an_upload_that_only_looks_different_is_part_of_an_application(
    site: Callable[..., Page],
) -> None:
    hidden = "<label>Resume<input type=file style='display:none'></label>"
    page = site({URL: f"<form>{hidden}<label>Email <input></label><button>Next</button></form>"})
    assert read_account_form(page) is None


B2C = "https://acmeprejoiner.b2clogin.com/acme.onmicrosoft.com/oauth2/v2.0/authorize"
# Microsoft's login for customers: the password first, then a code by email, on pages of one form.
B2C_LOGIN = f"""
<div id=one><form onsubmit="event.preventDefault(); one.hidden = true; two.hidden = false">
<h2>Sign in with your email address</h2>
<label for=signInName>Email Address</label><input type=email id=signInName>
<label for=password>Password</label><input type=password id=password>
<a href="#forgot">Forgot your password?</a><button id=next type=submit>Sign in</button>
<p>Don't have an account? <a href="#up">Sign up now</a></p></form></div>
<div id=two hidden><form id=attributeVerification onsubmit="event.preventDefault()"><ul><li>
<label for=email>Email Address</label>
<input id=email type=text value="asha@example.com" %s>
<div id=intro>Verification is necessary. Please click Send button.</div>
<div id=info hidden>Verification code has been sent to your inbox. Please copy it to the input box
below.</div>
<div id=wrap hidden><label for=ver>Verification code</label>
<input id=ver type=text placeholder="Verification code"></div>
<button type=button id=send onclick="window.steps = ['send']; send.hidden = intro.hidden = true;
  info.hidden = wrap.hidden = verify.hidden = again.hidden = false">Send verification code</button>
<button type=button id=verify hidden onclick="if (ver.value !== '482913') return;
  steps.push('verify'); email.disabled = true; wrap.hidden = verify.hidden = again.hidden = true;
  document.getElementById('continue').disabled = false">Verify code</button>
<button type=button id=again hidden onclick="steps.push('again')">Send new code</button></li></ul>
<button id=continue type=submit disabled onclick="steps.push('continue'); two.hidden = true;
  after.hidden = false">Continue</button><button type=button>Cancel</button></form></div>
<div id=after hidden>{FORM}</div>"""


def microsoft(text: str, name: str = "Microsoft on behalf of Acme") -> Mail:
    sender = "msonlineservicesteam@microsoftonline.com"
    subject = "Acme account email verification code"
    return Mail(text, name, sender, subject, text, datetime.now(UTC))


@pytest.mark.parametrize("state", ["disabled", "readonly", ""])
def test_a_login_can_ask_for_an_emailed_code_after_the_password(
    site: Callable[..., Page], make: Make, state: str
) -> None:
    page = site({B2C: B2C_LOGIN % state})
    inbox, said = Inbox(microsoft("Your code is: 482913")), list[str]()
    assert make(inbox, said=said, allowed=lambda _: True)(page.context), said
    assert page.evaluate("steps") == ["send", "verify", "continue"]
    assert page.locator("#after").is_visible()


def test_the_email_address_can_be_locked_beside_the_password(
    site: Callable[..., Page], make: Make
) -> None:
    locked = LOGIN_FORM.replace("<input name=email>", "<input value='asha@example.com' readonly>")
    page = site({OWN: locked})
    assert make(allowed=lambda _: True)(page.context)
    assert page.evaluate("sent")


def test_a_code_to_the_phone_is_not_even_asked_for(site: Callable[..., Page], make: Make) -> None:
    by_phone = "<p>We will send an SMS to +91 ***10</p><button>Send code</button>"
    page, said = site({ORACLE: by_phone}), list[str]()
    page.evaluate("addEventListener('click', () => { window.pressed = true })")
    assert find_problem(page) is RunState.PAUSED_LOGIN
    assert not make(Inbox(), said=said)(page.context)
    assert page.evaluate("window.pressed") is None
    assert "phone" in said[-1]


def test_a_code_the_user_typed_first_is_not_waited_for(
    site: Callable[..., Page], make: Make, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(module, "MAIL_WAIT_SECONDS", 30)
    page = site({ORACLE: CODE % (BOXES, "Verify", FORM)})
    said: list[str] = []

    class TypedMeanwhile(Inbox):
        def since(self, moment: datetime) -> list[Mail]:
            page.evaluate("document.body.innerHTML = window.form")
            return super().since(moment)

    inbox = TypedMeanwhile()
    assert make(inbox, said=said)(page.context)
    assert len(inbox.asked) == 1
    assert "certain" not in " ".join(said)


def test_without_the_code_that_sign_up_waits_for_the_user(
    site: Callable[..., Page], make: Make
) -> None:
    page, said = site({URL: STAGES}), list[str]()
    code = mail("The code for your payment is 482913", "team@elsewhere.example")
    assert not make(Inbox(code), said=said)(page.context)
    assert page.evaluate("steps") == ["send"]
    assert find_problem(page) is RunState.PAUSED_LOGIN
    assert "certain" in said[-1]


def test_an_email_that_is_not_certain_is_shown_to_the_user(
    site: Callable[..., Page], make: Make
) -> None:
    page, said = site({URL: STAGES}), list[str]()
    code = microsoft("Your code is: 482913")
    assert not make(Inbox(code), said=said)(page.context)
    assert "Acme account email verification code" in said[-1]
    assert "482913" not in " ".join(said)


def test_a_wrong_code_or_none_is_left_to_the_user(site: Callable[..., Page], make: Make) -> None:
    code = CODE % (BOXES, "Verify", FORM)
    page = site({ORACLE: code})
    oracle = "no-reply@mail.cloud.oracle.com"
    said: list[str] = []
    assert not make(Inbox(mail("Your code is 111111", oracle)), said=said)(page.context)
    assert page.evaluate("typed") == "111111"
    assert page.locator("h1").inner_text() == "Wrong code"
    page.goto(ORACLE)
    assert not make(None, said=said)(page.context)
    assert "not connected" in said[-1]
    by_phone = code.replace("a***@example.com", "your mobile number")
    page.context.route(ORACLE, lambda route: route.fulfill(body=by_phone, content_type="text/html"))
    page.goto(ORACLE)
    assert not make(Inbox(), said=said)(page.context)
    assert "phone" in said[-1]


LOGIN_FORM = (
    "<form onsubmit='event.preventDefault(); sent = true; history.pushState(0, 0, `/job`);"
    " document.body.innerHTML = window.form'>"
    "<label>Email <input name=email></label><label>Password <input type=password></label>"
    f"<button>Log in</button></form><script>window.form = `{FORM}`</script>"
)


def test_an_unknown_site_needs_a_yes_once(
    site: Callable[..., Page], make: Make, accounts: SiteAccounts
) -> None:
    page = site({ODD: LOGIN_FORM})
    asked: list[str] = []

    def refuse(host: str) -> bool:
        asked.append(host)
        return False

    sign_in = make(allowed=refuse)
    assert not sign_in(page.context)
    assert not sign_in(page.context)
    assert asked == ["acme-careers.example"]
    assert page.locator("[type=password]").input_value() == ""

    assert make(allowed=lambda _: True)(page.context)
    page.goto(ODD)
    assert make(allowed=refuse)(page.context)  # it was allowed before
    assert len(asked) == 1
    assert accounts.state("acme-careers.example") is AccountState.USED


def test_the_user_can_turn_the_question_off(site: Callable[..., Page], make: Make) -> None:
    page = site({ODD: LOGIN_FORM})
    assert make(asks=False)(page.context)


def test_the_companys_own_page_needs_no_yes(site: Callable[..., Page], make: Make) -> None:
    page = site({OWN: LOGIN_FORM})
    assert make()(page.context)


@pytest.mark.parametrize(
    "address",
    [
        "http://careers.acme.example/login",  # anybody on the way could read it
        "https://accounts.google.com/signin",
        "https://login.microsoftonline.com/common",
    ],
)
def test_the_password_is_never_typed_there(
    site: Callable[..., Page], make: Make, address: str
) -> None:
    page = site({address: LOGIN_FORM})
    assert not make(asks=False)(page.context)
    assert page.locator("[type=password]").input_value() == ""


def test_a_check_for_robots_is_left_to_the_user(site: Callable[..., Page], make: Make) -> None:
    check = "https://www.google.com/recaptcha/api2/anchor?k=1"
    frame = f"<iframe src='{check}' width=300 height=80></iframe><button>Log in"
    page = site({OWN: LOGIN_FORM.replace("<button>Log in", frame), check: "I am not a robot"})
    said: list[str] = []
    assert not make(asks=False, said=said)(page.context)
    assert page.evaluate("window.sent") is None
    assert "check for robots" in said[-1]
    # One that works unseen does not matter.
    page = site(
        {OWN + "2": LOGIN_FORM.replace("<button>Log in", frame.replace("k=1", "size=invisible"))}
    )
    page.goto(OWN + "2")
    assert make(asks=False)(page.context)


def test_a_portal_gets_a_login_but_never_a_new_account(
    site: Callable[..., Page], make: Make
) -> None:
    address = "https://www.linkedin.com/login"
    form = (
        "<div><div><label>Email or phone <input type=email></label></div>"
        "<div><label>Password <input type=password></label><button>Show</button></div>"
        "<button onclick='window.sent = true'>Sign in</button></div>"
        "<a href='/signup'>Sign up</a><button>Sign in with Apple</button>"
    )
    page = site({address: form, "https://www.linkedin.com/signup": "<p>New</p>"})
    assert not make()(page.context)
    assert page.evaluate("window.sent")
    assert page.url == address


def test_a_search_or_a_question_on_a_portal_is_no_login(
    site: Callable[..., Page], make: Make
) -> None:
    question = "<form><label>Email <input></label><button>Next</button></form>"
    page = site({"https://www.linkedin.com/jobs/view/1": question})
    assert not make()(page.context)
    assert page.locator("input").input_value() == ""


@pytest.mark.parametrize(
    "content",
    [
        # A code that confirms the sending of an application is for the user.
        "<label>Name <input></label><label>Security code <input></label><button>Submit</button>",
        "<label>Security code <input></label><button>Submit application</button>",
        "<label>Email <input></label><input type=file><button>Next</button>",
        "<label>Email <input></label><button>Next</button><button>Submit my application</button>",
        "<label>Email <input></label><button>Apply</button>",
    ],
)
def test_nothing_of_an_application_is_ever_sent(
    site: Callable[..., Page], make: Make, content: str
) -> None:
    page = site({URL: f"<form onsubmit='window.sent = true; return false'>{content}</form>"})
    assert not make(Inbox(mail("Your security code is 482913")))(page.context)
    assert page.evaluate("window.sent") is None


@pytest.mark.parametrize(
    ("content", "kind"),
    [
        ("<input type=password autocomplete=new-password><button>Sign in</button>", "log_in"),
        ("<input type=password><button>Create account</button>", "sign_up"),
        ("<h1>Register</h1><input type=password><button>Continue</button>", "sign_up"),
        ("<input type=password><input type=password><button>Next</button>", "sign_up"),
        (
            "<label>Current password <input type=password name=currentPassword></label>"
            "<input type=password><input type=password><button>Continue</button>",
            None,
        ),
        ("<input type=password autocomplete=current-password><button>Sign in</button>", "log_in"),
        ("<input type=password name=oldPassword><button>Continue</button>", None),
        (
            "<input type=password autocomplete=current-password>"
            "<input type=password autocomplete=new-password><button>Continue</button>",
            None,
        ),
        ("<p>Welcome</p>", None),
    ],
)
def test_login_and_sign_up_are_told_apart(
    site: Callable[..., Page], content: str, kind: str | None
) -> None:
    page = site({URL: f"<form><label>Email <input></label>{content}</form>"})
    if content.startswith("<p>"):
        page = site({URL + "2": content})
        page.goto(URL + "2")
    form = read_account_form(page)
    assert (form.kind if form else None) == (AccountPage(kind) if kind else None)


def test_links_to_other_sites_are_not_followed(site: Callable[..., Page]) -> None:
    page = site({URL: "<a href='https://evil.example/login'>Sign in</a>"})
    assert not follow_account_link(page, "log_in")
    page.set_content(
        "<a href='#in' onclick='window.near = false'>Sign in</a>"
        "<div><input><a href='#in' onclick='window.near = true'>Sign in</a></div>"
    )
    assert follow_account_link(page, "log_in", page.locator("input").element_handle())
    assert page.evaluate("near")


@pytest.mark.parametrize(
    "label", ["New User", "Create an account", "Register", "START APPLICATION"]
)
def test_the_ways_to_a_new_account(site: Callable[..., Page], label: str) -> None:
    page = site({URL: f"<button type=button onclick='window.up = 1'>{label}</button>"})
    assert follow_account_link(page, "sign_up")
    assert page.evaluate("up") == 1
    # Taleo builds it in an old way.
    page.set_content(f"<input type=button value='New User' onclick='window.up = 2'>{label}")
    assert follow_account_link(page, "sign_up")
    assert page.evaluate("up") == 2


def test_only_checkboxes_can_be_accepted(site: Callable[..., Page]) -> None:
    page = site({URL: "<button>Apply</button><input type=checkbox style='opacity:0;width:0'>"})
    button, box = page.locator("button, input").element_handles()
    with pytest.raises(UnsafeClickError):
        accept_terms(button)
    assert accept_terms(box)


def test_a_button_outside_the_form_of_the_login_is_not_pressed(site: Callable[..., Page]) -> None:
    page = site(
        {
            URL: "<button onclick='window.sent = true'>Log in</button><label>Search <input></label>"
            "<form><label>Email <input id=e></label><input type=password id=p></form>"
        }
    )
    fields = page.locator("#e, #p").element_handles()
    assert not send_account_form("log_in", fields)
    assert page.evaluate("window.sent") is None


def test_terms_are_only_accepted_where_the_login_may_be_used(
    site: Callable[..., Page], make: Make
) -> None:
    start = START.split("<script>")[0]
    portal = "https://unstop.com/auth/login"
    page = site({ODD: start, portal: start})
    assert not make(allowed=lambda _: False)(page.context)
    assert page.locator("[type=email]").input_value() == ""
    page.goto(portal)
    assert not make()(page.context)
    assert not page.locator("#terms").is_checked()


def test_a_login_that_appears_late_is_waited_for(
    site: Callable[..., Page], make: Make, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(module, "FORM_WAIT_SECONDS", 5)
    address = "https://www.linkedin.com/login"
    form = (
        "<label>Email or phone <input type=email autocomplete='username webauthn'></label>"
        "<label>Password <input type=password autocomplete=current-password>"
        "</label><button type=button onclick='sent = true'>Sign in</button>"
    )
    page = site(
        {address: f"<script>setTimeout(() => document.body.innerHTML = `{form}`, 900)</script>"}
    )
    make()(page.context)
    assert page.evaluate("window.sent")


def test_a_form_that_is_drawn_during_a_look_is_read_again(
    site: Callable[..., Page], make: Make, monkeypatch: pytest.MonkeyPatch
) -> None:
    page = site(
        {
            OWN: "<form onsubmit='window.sent = true; return false'><label>Email <input type=email>"
            "</label><label>Password <input type=password></label><button>Log in</button></form>"
        }
    )
    read, looks = read_account_form, itertools.count()

    def half_drawn(page: Page) -> AccountForm | None:
        form = read(page)
        return replace(form, email=None) if form and next(looks) == 0 else form

    monkeypatch.setattr(module, "read_account_form", half_drawn)
    make(allowed=lambda _: True)(page.context)
    assert page.evaluate("window.sent")


def test_a_button_that_appears_after_typing_is_waited_for(
    site: Callable[..., Page], make: Make, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(module, "BUTTON_WAIT_SECONDS", 3)
    show = "setTimeout(() => go.hidden = false, 300)"
    address = "https://unstop.com/auth/login"
    page = site(
        {
            address: f"<form onsubmit='sent = 1; return false'><label>Email <input type=email"
            f' oninput="{show}"></label><button id=go hidden>Continue</button></form>'
        }
    )
    make()(page.context)
    assert page.evaluate("window.sent")
    assert page.locator("input").input_value() == "asha@example.com"


def test_the_buttons_of_an_email_page(site: Callable[..., Page]) -> None:
    page = site({URL: "<form><label>Email <input id=e type=email></label><button></button></form>"})
    for text in ("Continue", "Next", "Send code", "Continue with email"):
        page.locator("button").evaluate("(el, text) => el.innerText = text", text)
        assert account_button("email", page.locator("#e").element_handles())
    # "Ok, Continue" closes a notice about cookies on Unstop.
    for text in (
        "Apply",
        "Continue with Google",
        "Ok, Continue",
        "Subscribe",
        "Submit application",
    ):
        page.locator("button").evaluate("(el, text) => el.innerText = text", text)
        assert not account_button("email", page.locator("#e").element_handles())


PHONE = """<h1>Log in to apply</h1><div id=box>
  <label>Mobile number <input type=tel id=number></label>
  <button onclick="window.sent = 'code'">Send OTP</button></div>"""


def test_a_login_by_phone_only_is_left_to_the_user(site: Callable[..., Page], make: Make) -> None:
    page, said = site({URL: PHONE}), list[str]()
    form = read_account_form(page)
    assert form
    assert form.kind is AccountPage.PHONE
    assert find_problem(page) is RunState.PAUSED_LOGIN
    assert not make(said=said)(page.context)
    assert said == [f"{HOST} only lets people in with a phone number and a code sent to it."]
    # Nothing is typed, and no code is asked for.
    assert page.locator("#number").input_value() == ""
    assert page.evaluate("window.sent") is None


def test_the_way_by_email_is_taken_where_a_phone_number_comes_first(
    site: Callable[..., Page], make: Make
) -> None:
    by_email = workday(account=PASSWORD, first="in")
    way = '<button onclick="box.hidden = true; main.hidden = false">Continue with email</button>'
    start = PHONE + way + by_email.replace("<div id=main>", "<div id=main hidden>")
    page = site({URL: start})
    assert make()(page.context)
    assert page.evaluate("sent") == ["in"]


@pytest.mark.parametrize(
    "form",
    [
        "<h1>Contact details</h1><label>Phone <input type=tel></label><button>Next</button>",
        "<h1>Log in</h1><label>Phone <input></label><label>City <input></label>"
        "<label>Notice period <input></label><button>Next</button>",
        "<h1>Sign up for news</h1><label>Search jobs <input></label>",
    ],
)
def test_a_question_for_the_phone_number_is_no_login(site: Callable[..., Page], form: str) -> None:
    page = site({URL: form})
    assert read_account_form(page) is None
    assert find_problem(page) is None


def test_a_code_page_waits_for_the_user(site: Callable[..., Page]) -> None:
    page = site(
        {URL: "<p>We sent an SMS.</p><label>Enter OTP <input></label><button>Verify</button>"}
    )
    assert find_problem(page) is RunState.PAUSED_LOGIN
