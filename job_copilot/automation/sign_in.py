"""Get past a login page with the login the user saved, creating an account where there is none.

The password and the emailed codes are typed here and nowhere else. They are never logged.
"""

import contextlib
import json
import re
import time
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Protocol
from urllib.parse import urlsplit

from playwright.sync_api import BrowserContext, ElementHandle, Error, Page

from job_copilot.automation.account_page import (
    AccountForm,
    AccountPage,
    is_application,
    read_account_form,
)
from job_copilot.automation.assistant import RunState, clear_the_way, find_problem
from job_copilot.automation.browser import current_page
from job_copilot.automation.click_guard import (
    accept_terms,
    accept_terms_in_window,
    account_button,
    follow_account_link,
    press_lone_button,
    send_account_form,
    type_code,
)
from job_copilot.automation.form_filler import fill_form
from job_copilot.automation.form_reader import read_form
from job_copilot.core.answers import AnswerBook
from job_copilot.core.application_email import EmailError
from job_copilot.core.job_url import PORTAL_DOMAINS, employer_host, identify_site
from job_copilot.core.mail_code import (
    describe_for_log,
    describe_other_code,
    find_code,
    find_doubtful_code,
    find_likely_code,
    find_link,
)
from job_copilot.core.mailbox import Mail
from job_copilot.core.site_login import (
    AccountState,
    SiteAccounts,
    SiteLogin,
    is_company_page,
    is_for_other_account,
    is_known_system,
)

MAX_PAGES = 12
MAX_CODES = 2
MAX_MESSAGE = 200
ANSWER_WAIT_SECONDS = 20
FORM_WAIT_SECONDS = 10
BUTTON_WAIT_SECONDS = 3
CODE_CHECK_SECONDS = 15
REFUSED_LOOKS = 6
MAIL_WAIT_SECONDS = 240
# When to ask the user about a code whose sender is not certain, and to say that it takes long.
DOUBT_SECONDS = 10
SLOW_SECONDS = 60
# When to ask once more for a code. Oracle sends another one only a minute after the last one.
ASK_AGAIN_SECONDS = 70
MAIL_PAUSE_MS = 4000
STEADY_LOOKS = 4
LOOK_MS = 400
TYPING_TIMEOUT_MS = 3000
# The clocks of this computer and of Gmail can differ a little.
CLOCK_DIFFERENCE = timedelta(seconds=30)
# A code that was asked for before JobCopilot looked at the page.
RECENT = timedelta(minutes=3)

_WANTS_LINK = re.compile(
    r"\b(?:verify|confirm|activate|validate) (?:your |the )?(?:candidate )?(?:e-?mail|account)"
    r"|\b(?:verification|activation|confirmation) (?:link|e-?mail)"
    r"|\bcheck your (?:e-?mail|inbox)",
    re.IGNORECASE,
)
# Not "Already have an account?", which every sign-up page asks.
_ACCOUNT_EXISTS = re.compile(
    r"already (?:exists?|registered|in use|an account|have an account|associated"
    r"|been (?:used|registered|taken))\b(?!\s*\?)"
    r"|e-?mail (?:address )?is (?:already )?(?:taken|registered|in use)|account exists",
    re.IGNORECASE,
)
_BY_PHONE = re.compile(
    r"\b(?:sms|text message|whats ?app|authenticator|(?:mobile|phone)(?: number)?)\b", re.I
)
_CAPTCHA = re.compile(
    r"recaptcha/(?:api2|enterprise)/(?:anchor|bframe)|hcaptcha\.com|challenges\.cloudflare\.com"
    r"|arkoselabs\.com|funcaptcha",
    re.IGNORECASE,
)
_BY_EMAIL = re.compile(r"\be-?mail\b|@", re.IGNORECASE)
_DIGITS = re.compile(r"\d+")
_MENTIONS_CODE = re.compile(r"\b(?:code|passcode|otp|pin)\b", re.IGNORECASE)
# How a page is built, without anything that is typed or shown in its fields.
_SKELETON = """() => ({
  fields: [...document.querySelectorAll('input, textarea, select, iframe')].slice(0, 25).map(el => {
    const box = el.getBoundingClientRect();
    return [el.tagName, el.type, el.id, el.name, el.maxLength, el.getAttribute('autocomplete'),
      el.getAttribute('aria-label'), Math.round(box.width), Math.round(box.height),
      el.checkVisibility()].map(value => String(value ?? '').slice(0, 60)).join('|');
  }),
  buttons: [...document.querySelectorAll('button, [role=button], input[type=submit]')]
    .filter(el => el.checkVisibility()).slice(0, 15)
    .map(el => (el.innerText || el.value || '').trim().slice(0, 40)),
})"""


class NewMail(Protocol):
    def since(self, moment: datetime) -> list[Mail]: ...


@dataclass
class _Site:
    """What was already tried at one address. Nothing is tried again and again."""

    done: set[str] = field(default_factory=set)
    codes: int = 0
    asked_at: datetime | None = None
    is_refused: bool = False
    # Whether the site said that there is an account, or confirmed the new one.
    has_account: bool = False
    is_created: bool = False
    # The lines on the page before a form was sent.
    lines: set[str] = field(default_factory=set)


def _is_login(page: Page) -> bool:
    return find_problem(page) is RunState.PAUSED_LOGIN


@dataclass
class SignIn:
    login: SiteLogin
    accounts: SiteAccounts
    # Knows what a sign-up asks for besides the email address and the password.
    book: AnswerBook | None
    # Whether to type the login at an address that is not known, as the user says.
    may_use_at: Callable[[str], bool]
    # Opens the user's mail, or None if it is not connected.
    open_mail: Callable[[], AbstractContextManager[NewMail]] | None
    say: Callable[[str], None]
    # Raises if the user pressed Stop.
    check: Callable[[], None] = lambda: None
    company: str = ""
    # Whether to use the code of this email, whose sender is not certain, as the user says.
    may_use_mail: Callable[[str], bool] = lambda _: False
    # Keeps what the pages and emails looked like, to find out why a login failed. Never a code,
    # a password or anything that was typed.
    note: Callable[[str], None] = lambda _: None
    _sites: dict[str, _Site] = field(default_factory=dict)
    _used_mails: set[str] = field(default_factory=set)

    def __call__(
        self, context: BrowserContext, is_login: Callable[[Page], bool] = _is_login
    ) -> bool:
        """Work through the login that is open. Returns whether the way is free now."""
        went_on = False
        for _ in range(MAX_PAGES):
            self.check()
            page = current_page(context)
            needs_login = is_login(page)
            wait = FORM_WAIT_SECONDS if needs_login else STEADY_LOOKS * LOOK_MS / 1000 * went_on
            form = _form_within(page, wait)
            if form or needs_login:
                clear_the_way(page)
            self._note_page(page, form, needs_login=needs_login)
            if find_problem(page) is RunState.PAUSED_BLOCKED:
                return False
            # On a portal, only its login is meant and not a form that asks for an email.
            is_other = form is None or identify_site(page.url) in PORTAL_DOMAINS
            if not needs_login and is_other and not self._waits_for_link(page, form):
                break
            try:
                if not self._go_on(context, page, form):
                    return False
            except Error as error:
                if "closed" in error.message:
                    raise
                self.say("The login page did not react as expected.")
                return False
            went_on = True
        else:
            return False
        if went_on:
            self._record()
        return went_on

    def _go_on(self, context: BrowserContext, page: Page, form: AccountForm | None) -> bool:
        """Take one step. Returns whether to look again."""
        parts = urlsplit(page.url)
        is_safe = parts.scheme == "https" or parts.hostname in ("localhost", "127.0.0.1")
        if not is_safe or is_for_other_account(page.url):
            return False
        host = employer_host(page.url)
        site = self._sites.setdefault(host, _Site())
        if self._waits_for_link(page, form):
            return self._confirm_by_link(context, page, site)
        before = _state(page)
        if form is None or form.kind is AccountPage.PHONE:
            # The way from the sign-up to the login can lead there once more.
            is_open = self._once(site, "with_password") or self._once(site, "with_password again")
            moved = is_open and follow_account_link(page, "with_password")
            if form and not moved:
                self.say(f"{host} only lets people in with a phone number and a code sent to it.")
        elif form.kind is AccountPage.SEND_CODE:
            moved = self._have_code_sent(page, site)
        elif form.kind is AccountPage.CODE:
            moved = self._enter_code(page, form, site)
        elif form.kind is AccountPage.EMAIL:
            # Going on from such a page can already create an account, if it has terms to accept.
            may_use = not form.terms or self._may_use(page.url, host, site)
            moved = may_use and self._once(site, form.kind) and self._send(page, form, site)
        else:
            may_use = self._may_use(page.url, host, site)
            moved = may_use and self._log_in_or_sign_up(page, form, site, host)
        if moved:
            _wait_for_answer(context, page, before)
        return moved

    def _log_in_or_sign_up(self, page: Page, form: AccountForm, site: _Site, host: str) -> bool:
        may_create = self._may_create_at(page.url)
        if form.kind is AccountPage.LOG_IN:
            is_new = site.is_created and self._once(site, "log_in to the new account")
            if self._once(site, form.kind) or is_new:
                return self._send(page, form, site)
            may_create = may_create and not site.has_account
            if may_create and AccountPage.SIGN_UP not in site.done:
                return follow_account_link(page, "sign_up", form.passwords[0])
            return self._was_refused(host)

        if AccountPage.SIGN_UP in site.done and _ACCOUNT_EXISTS.search(_news(page, site)):
            site.has_account, site.is_created = True, False
        is_known = self.accounts.state(host) in (AccountState.USED, AccountState.CREATED)
        if site.has_account or is_known or not may_create:
            if AccountPage.LOG_IN not in site.done:
                return follow_account_link(page, "log_in", form.passwords[0])
            return self._was_refused(host)
        if self._once(site, form.kind):
            site.is_created = True
            return self._send(page, form, site)
        why = self._hidden(_news(page, site))
        self.note(f"no account was created: {why or 'the page says nothing new'}")
        self.say(f"{host} did not create the account. " + (f"It says: {why}" if why else ""))
        return False

    def _hidden(self, text: str) -> str:
        """A site's message without the login, short enough to show."""
        for secret in (self.login.password, self.login.email):
            text = re.sub(re.escape(secret), "\u2026", text, flags=re.IGNORECASE)
        return " ".join(text.split())[:MAX_MESSAGE]

    def _was_refused(self, host: str) -> bool:
        """Trying a wrong password again and again would lock the account."""
        self.accounts.record(host, self.login.email, AccountState.REFUSED)
        self.note("the login was refused")
        self.say(f"{host} did not accept your saved login. Log in there yourself this time.")
        return False

    def _may_create_at(self, url: str) -> bool:
        return self.login.creates_accounts and identify_site(url) not in PORTAL_DOMAINS

    def _send(self, page: Page, form: AccountForm, site: _Site) -> bool:
        """Fill in the form and press its button."""
        if form.kind is AccountPage.SIGN_UP and self.book:
            fill_form(page, self.book, self.company, None)  # the name, for example
        if form.kind is not AccountPage.LOG_IN and self._may_create_at(page.url):
            for box in form.terms:
                accept_terms(box)
            if form.kind is AccountPage.SIGN_UP and not accept_terms_in_window(page):
                self.say("Accept the site's privacy statement yourself, then create the account.")
                return False
        for box in [*([form.email] if form.email else []), *form.email_again]:
            if box.input_value() != self.login.email:  # one that was checked may be locked
                _type(box, self.login.email)
        for password in form.passwords:
            _type(password, self.login.password)
        if _shows_captcha(page):
            self.say("Your saved login is filled in. Do the check for robots, then go on.")
            return False
        site.asked_at, site.lines = datetime.now(UTC), _lines(page)
        if self._press_button(page, form):
            return True
        self.say("Your saved login is filled in, but its button has to be pressed by you.")
        return False

    def _press_button(self, page: Page, form: AccountForm) -> str:
        """Returns what it says, or nothing if it could not be pressed."""
        deadline = time.monotonic() + BUTTON_WAIT_SECONDS
        while True:  # some show it only once everything is filled in
            is_late = time.monotonic() > deadline
            button = account_button(form.kind, form.fields)
            if button and send_account_form(form.kind, form.fields):
                self.note(f"pressed: {button}")
                return button
            if is_late:
                self.note(f"could not press: {button or 'no button found'}")
                return ""
            clear_the_way(page)  # it can come late, and lie over the button
            page.wait_for_timeout(LOOK_MS)

    def _goes_to_phone(self, page: Page) -> bool:
        text = _text(page)
        if not _BY_PHONE.search(text) or _BY_EMAIL.search(text):
            return False
        self.say("The code goes to your phone, so you have to type it.")
        return True

    def _have_code_sent(self, page: Page, site: _Site) -> bool:
        if self._goes_to_phone(page) or not self._once(site, AccountPage.SEND_CODE):
            return False
        site.asked_at = datetime.now(UTC)
        return press_lone_button(page, "send_code")

    def _enter_code(self, page: Page, form: AccountForm, site: _Site) -> bool:
        if site.codes >= MAX_CODES or (site.codes and not self._ask_again(page, form, site)):
            self.say("The site did not accept the code from your email.")
            return False
        site.codes += 1
        if self._goes_to_phone(page):
            return False
        self.say("Waiting for the code in your Gmail.")
        address = page.url
        code = self._from_mail(
            page,
            site,
            lambda mails: find_code(mails, address, self.company, form.length),
            lambda: _waits_for_code(page),
            lambda mails: find_likely_code(
                mails, address, self.company, form.length, is_trusted=self._is_trusted(address)
            ),
            lambda mails: find_doubtful_code(mails, address, self.company, form.length),
            lambda: follow_account_link(page, "new_code", form.code[0]),
        )
        if not code:
            return not _waits_for_code(page)  # the user may have typed it meanwhile
        form = read_account_form(page) or form  # asking again can draw new boxes
        before = _state(page)
        if not _type_code(page, form.code, code):
            self.note("the boxes did not take the code")
            self.say("The code is in your Gmail. Type it yourself, this page does not take it.")
            return False
        page.wait_for_timeout(LOOK_MS * 2)  # some pages go on as soon as the code is complete
        self.say("Entered the code from your email.")
        if page.url == before[0] and _still_hold(form.code, code):
            button = self._press_button(page, form)
            if "code" in button or "otp" in button:
                _go_on_after(page, form.code)
            if not button and _still_hold(form.code, code):
                self.say("Its button has to be pressed by you.")
                return False
        _wait_for_check(page, before)
        return True

    def _is_trusted(self, url: str) -> bool:
        """Whether a page is no trap: a known system, or a site that the user allowed before."""
        state = self.accounts.state(employer_host(url))
        return is_known_system(url) or state not in (None, AccountState.REFUSED)

    def _ask_again(self, page: Page, form: AccountForm, site: _Site) -> bool:
        """After a code was refused. The next email counts then."""
        asked_at = datetime.now(UTC)
        if not follow_account_link(page, "new_code", form.code[0]):
            return False
        self.note("asked for a new code")
        site.asked_at = asked_at
        for box in form.code:
            with contextlib.suppress(Error):  # the site may have drawn new ones
                box.fill("", timeout=TYPING_TIMEOUT_MS)
        return True

    def _waits_for_link(self, page: Page, form: AccountForm | None) -> bool:
        """Some sites only let a new account in after a link in an email was opened."""
        site = self._sites.get(employer_host(page.url))
        if site is None or not site.is_created or "link" in site.done:
            return False
        text = "" if form and form.kind is AccountPage.CODE else _text(page)
        return bool(_WANTS_LINK.search(text)) and not _ACCOUNT_EXISTS.search(text)

    def _confirm_by_link(self, context: BrowserContext, page: Page, site: _Site) -> bool:
        site.done.add("link")
        self.say("Waiting for the email that confirms your new account.")
        link = self._from_mail(page, site, lambda mails: find_link(mails, page.url, self.company))
        if not link:
            return False
        tab = context.new_page()
        try:
            tab.goto(link, wait_until="domcontentloaded")
            tab.wait_for_timeout(LOOK_MS * STEADY_LOOKS)
        finally:
            tab.close()
        self.say("Confirmed your email address with the link in the email.")
        site.has_account = True
        site.done.discard(AccountPage.LOG_IN)  # it can only work now
        page.reload(wait_until="domcontentloaded")
        return True

    def _from_mail(
        self,
        page: Page,
        site: _Site,
        find: Callable[[list[Mail]], str | None],
        is_needed: Callable[[], bool] = lambda: True,
        find_likely: Callable[[list[Mail]], tuple[str, str] | None] = lambda _: None,
        find_doubtful: Callable[[list[Mail]], tuple[str, str] | None] = lambda _: None,
        ask_again: Callable[[], bool] = lambda: False,
    ) -> str | None:
        """What `find` finds in the emails that came since the site was asked."""
        if self.open_mail is None:
            self.say(f"The Gmail of {self.login.email} is not connected, so its codes stay unread.")
            return None
        since = (site.asked_at or datetime.now(UTC) - RECENT) - CLOCK_DIFFERENCE
        started = time.monotonic()
        address, other, is_slow, has_asked, is_repeated = page.url, "", False, False, False
        mails: list[Mail] = []
        try:
            with self.open_mail() as inbox:
                while True:
                    mails = [m for m in inbox.since(since) if m.message_id not in self._used_mails]
                    if found := find(mails):
                        self._used_mails |= {mail.message_id for mail in mails}
                        return found
                    other = describe_other_code(mails, address, self.company)
                    if not is_needed():
                        return None
                    waited = time.monotonic() - started
                    may_doubt = waited >= min(DOUBT_SECONDS, MAIL_WAIT_SECONDS)
                    if may_doubt and (likely := find_likely(mails)):
                        self.say(f"Using the code of this email: {likely[0]}")
                        self._used_mails |= {mail.message_id for mail in mails}
                        return likely[1]
                    can_ask = may_doubt and not has_asked
                    if can_ask and (doubtful := find_doubtful(mails)):
                        has_asked = True
                        if self.may_use_mail(doubtful[0]) and is_needed():
                            self._used_mails |= {mail.message_id for mail in mails}
                            return doubtful[1]
                    if waited > MAIL_WAIT_SECONDS:
                        break
                    if waited > ASK_AGAIN_SECONDS and not is_repeated:
                        is_repeated = True
                        if ask_again():
                            self.note("asked once more, as no email had come")
                    if waited > SLOW_SECONDS and not is_slow:
                        is_slow = True
                        self.say("Still waiting. You can also type the code yourself.")
                    self.check()
                    page.wait_for_timeout(MAIL_PAUSE_MS)
        except EmailError as error:
            self.say(str(error))
            return None
        finally:
            for mail in mails:
                self.note(f"email: {describe_for_log(mail, address, self.company)}")
            self.note(f"{len(mails)} new emails after {time.monotonic() - started:.0f} s")
        self.say("No email with it arrived that is certain to be from this site.")
        if other:
            self.say(f"It may be this one, which you can check yourself: {other}")
        return None

    def _note_page(self, page: Page, form: AccountForm | None, *, needs_login: bool) -> None:
        with contextlib.suppress(Error, ValueError):
            parts = urlsplit(page.url)
            what = f"{form.kind}, {len(form.code)} code boxes" if form else "no form recognised"
            self.note(f"{parts.hostname}{parts.path}: {what}, needs a login: {needs_login}")
            if form is None and _MENTIONS_CODE.search(_text(page)) and not is_application(page):
                self.note(f"unknown page about a code: {json.dumps(page.evaluate(_SKELETON))}")

    def _may_use(self, url: str, host: str, site: _Site) -> bool:
        if site.is_refused:
            return False
        state = self.accounts.state(host)
        if state is AccountState.REFUSED:
            site.is_refused = True
            self.say(
                f"{host} did not accept your saved login before, so it is not tried again. "
                "Save it again on the Accounts page to try it once more."
            )
            return False
        if is_known_system(url) or not self.login.asks_first or state:
            return True
        if is_company_page(url, self.company):
            return True
        if not self.may_use_at(host):
            site.is_refused = True
            return False
        self.accounts.record(host, self.login.email, AccountState.ALLOWED)
        return True

    def _record(self) -> None:
        for host, site in self._sites.items():
            if site.codes or site.done & {AccountPage.LOG_IN, AccountPage.SIGN_UP}:
                state = AccountState.CREATED if site.is_created else AccountState.USED
                self.accounts.record(host, self.login.email, state)
                self.say(f"{'Created an account' if site.is_created else 'Logged in'} at {host}.")

    @staticmethod
    def _once(site: _Site, what: str) -> bool:
        if what in site.done:
            return False
        site.done.add(what)
        return True


def _type_code(page: Page, boxes: list[ElementHandle], code: str) -> bool:
    """Into one field, or a character into each box. Some scripts only listen to the keyboard.

    Returns whether the page took it.
    """
    characters = [code] if len(boxes) == 1 else list(code)
    with contextlib.suppress(Error):  # the script may draw the boxes again after each character
        for box, text in zip(boxes, characters, strict=True):
            _type(box, text, leave=False)
    page.wait_for_timeout(LOOK_MS)
    try:
        if not _is_shown(boxes) or _typed(boxes) == code:
            return True
        form = read_account_form(page)
        boxes = form.code if form and form.code else boxes
        for box in boxes:
            box.fill("", timeout=TYPING_TIMEOUT_MS)
        type_code(page, boxes[0], code)
        page.wait_for_timeout(LOOK_MS)
        return not _is_shown(boxes) or _typed(boxes) == code
    except Error as error:  # its message could repeat the code
        what = "closed" if "closed" in error.message else "changed"
        raise Error(f"The page was {what} while the code was typed") from None


def _still_hold(boxes: list[ElementHandle], code: str) -> bool:
    """Whether the page has done nothing yet with the code in its boxes."""
    with contextlib.suppress(Error):
        return all(box.is_visible() and box.is_enabled() for box in boxes) and _typed(boxes) == code
    return False


def _typed(boxes: list[ElementHandle]) -> str:
    return "".join(box.input_value() for box in boxes)


def _waits_for_code(page: Page) -> bool:
    """Whether the page still wants a code, and nobody has begun to type there."""
    with contextlib.suppress(Error):
        form = read_account_form(page)
        return form is not None and form.kind is AccountPage.CODE and not _typed(form.code)
    return False


def _wait_for_check(page: Page, before: tuple[str, int, str]) -> None:
    """Until the site has accepted or refused the code.

    Oracle shows a progress bar, then the boxes once more for a moment, and only then goes on.
    So only boxes that stay there with a message mean a refusal.
    """
    deadline, looks = time.monotonic() + CODE_CHECK_SECONDS, 0
    while time.monotonic() < deadline and page.url == before[0]:
        with contextlib.suppress(Error):  # between two pages
            form = read_account_form(page)
            if form.kind is not AccountPage.CODE if form else read_form(page, everywhere=True):
                return
            looks = looks + 1 if form and _has_changed(page, before) else 0
            if looks > REFUSED_LOOKS:
                return
        page.wait_for_timeout(LOOK_MS)


def _go_on_after(page: Page, code: list[ElementHandle]) -> None:
    """Microsoft's pages check the code first, and then have another button to go on."""
    address, deadline = page.url, time.monotonic() + CODE_CHECK_SECONDS
    while time.monotonic() < deadline and page.url == address:
        if not _is_shown(code) and (press_lone_button(page, "go_on") or read_form(page)):
            return
        page.wait_for_timeout(LOOK_MS)


def _is_shown(boxes: list[ElementHandle]) -> bool:
    with contextlib.suppress(Error):  # another page is open
        return any(box.is_visible() for box in boxes)
    return False


def _type(element: ElementHandle, text: str, *, leave: bool = True) -> None:
    try:
        element.fill(text, timeout=TYPING_TIMEOUT_MS)
    except Error as error:  # its message repeats the text, which must not get into a log
        what = "closed" if "closed" in error.message else "changed"
        raise Error(f"The page was {what} while the login was typed") from None
    if leave:  # that is when a site checks it
        element.evaluate("el => el.blur()")


def _form_within(page: Page, seconds: float) -> AccountForm | None:
    """The form, once the page has drawn it.

    A page that is drawn during a look can seem to have a password but no email. So only what
    two looks find alike counts.
    """
    deadline = time.monotonic() + seconds
    last: tuple[str, int] | None = None
    while True:
        form = None
        with contextlib.suppress(Error):  # between two pages
            form = read_account_form(page)
        found = (form.kind.value, len(form.fields)) if form else None
        if form and found == last:
            return form
        if form is None and time.monotonic() >= deadline:
            return None
        last = found
        page.wait_for_timeout(LOOK_MS)


def _shows_captcha(page: Page) -> bool:
    """Whether a check for robots is part of the form. Those that work unseen show nothing."""
    for frame in page.frames[1:]:
        with contextlib.suppress(Error):
            if _CAPTCHA.search(frame.url) and "size=invisible" not in frame.url:
                element = frame.frame_element()
                box = element.bounding_box()
                if element.is_visible() and box and box["width"] > 1 and box["y"] > -box["height"]:
                    return True
    return False


def _text(page: Page) -> str:
    with contextlib.suppress(Error):
        return page.locator("body").inner_text()
    return ""


def _lines(page: Page) -> set[str]:
    return {line.strip() for line in _text(page).splitlines()}


def _news(page: Page, site: _Site) -> str:
    """What the page says now that it did not say before the form was sent."""
    lines = (line.strip() for line in _text(page).splitlines())
    return "\n".join(line for line in lines if line and line not in site.lines)


def _state(page: Page) -> tuple[str, int, str]:
    passwords = 0
    with contextlib.suppress(Error):
        passwords = page.locator("input[type=password]").count()
    return page.url, passwords, _text(page)


def _without_digits(state: tuple[str, int, str]) -> tuple[str, int, str]:
    """A countdown to the next code changes a page all the time, but means nothing."""
    return *state[:2], _DIGITS.sub("", state[2])


def _has_changed(page: Page, before: tuple[str, int, str]) -> bool:
    return _without_digits(_state(page)) != _without_digits(before)


def _wait_for_answer(context: BrowserContext, page: Page, before: tuple[str, int, str]) -> None:
    """Wait for another page, or for a message on this one."""
    deadline = time.monotonic() + ANSWER_WAIT_SECONDS
    before = last = _without_digits(before)
    looks = 0
    while time.monotonic() < deadline:
        if current_page(context) != page:
            return
        page.wait_for_timeout(LOOK_MS)
        now = _without_digits(_state(page))
        looks = looks + 1 if now == last else 0
        last = now
        # "Please wait" also changes the page, so only what stays counts.
        if now != before and looks >= STEADY_LOOKS:
            return
