"""The login for company sites is kept safe, and codes are only taken from the right emails."""

import sqlite3
import sys
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage
from pathlib import Path

import pytest

from job_copilot.core.job_url import main_domain
from job_copilot.core.mail_code import (
    describe_for_log,
    describe_other_code,
    find_code,
    find_likely_code,
    find_link,
    is_from_site,
)
from job_copilot.core.mailbox import Mail, read_mail
from job_copilot.core.site_login import (
    LOGIN_FILE,
    AccountState,
    SiteAccounts,
    SiteLogin,
    forget_site_login,
    is_for_other_account,
    is_known_system,
    load_site_login,
    login_customer,
    names_company,
    save_site_login,
)
from job_copilot.core.vault import VaultError

LOGIN = SiteLogin("asha@example.com", "made-up-Passw0rd!", creates_accounts=True)
WORKDAY = "https://acme.wd1.myworkdayjobs.com/Careers/job/1/apply"
NOW = datetime(2026, 12, 29, 10, 0, tzinfo=UTC)


def mail(
    text: str,
    sender: str = "acme@myworkday.com",
    subject: str = "Your account",
    minutes: int = 0,
    links: tuple[str, ...] = (),
) -> Mail:
    at = NOW + timedelta(minutes=minutes)
    return Mail(f"{sender}{minutes}{text}", "", sender, subject, text, at, links=links)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_the_login_is_saved_encrypted_and_can_be_forgotten(tmp_path: Path) -> None:
    assert load_site_login(tmp_path) is None
    save_site_login(tmp_path, LOGIN)
    assert load_site_login(tmp_path) == LOGIN
    stored = (tmp_path / LOGIN_FILE).read_bytes()
    assert b"Passw0rd" not in stored
    assert b"asha" not in stored
    assert "Passw0rd" not in repr(LOGIN)  # it must not end up in a log
    (tmp_path / LOGIN_FILE).write_bytes(b"broken")
    with pytest.raises(VaultError, match="Accounts page"):
        load_site_login(tmp_path)
    forget_site_login(tmp_path)
    forget_site_login(tmp_path)
    assert load_site_login(tmp_path) is None


@pytest.mark.parametrize(("email", "password"), [("asha", "x"), ("a b@c.de", "x"), ("a@b.co", "")])
def test_an_incomplete_login_is_refused(tmp_path: Path, email: str, password: str) -> None:
    with pytest.raises(ValueError, match="Enter"):
        save_site_login(tmp_path, SiteLogin(email, password))
    assert not (tmp_path / LOGIN_FILE).exists()


def test_known_systems_and_other_accounts_are_told_apart() -> None:
    assert is_known_system(WORKDAY)
    assert is_known_system("https://www.linkedin.com/login")
    # Anybody can register such an address.
    assert not is_known_system("https://acme.myworkdayjobs.com.login.example/apply")
    assert not is_known_system("https://careers.acme.com/login")
    assert is_for_other_account("https://accounts.google.com/signin")
    assert not is_for_other_account("https://notgoogle.com/signin")


def test_an_account_that_was_created_stays_marked(db: sqlite3.Connection) -> None:
    accounts = SiteAccounts(db)
    assert accounts.state("acme.com") is None
    accounts.record("acme.com", "a@b.co", AccountState.ALLOWED)
    accounts.record("acme.com", "a@b.co", AccountState.CREATED)
    accounts.record("acme.com", "a@b.co", AccountState.USED)
    assert accounts.state("acme.com") is AccountState.CREATED
    assert [row["site"] for row in accounts.all()] == ["acme.com"]


@pytest.mark.parametrize(
    ("host", "main"),
    [
        ("careers.acme.com", "acme.com"),
        ("careers.acme.co.in", "acme.co.in"),
        ("acme.in", "acme.in"),
        ("localhost", "localhost"),
    ],
)
def test_the_registered_part_of_an_address(host: str, main: str) -> None:
    assert main_domain(host) == main


@pytest.mark.parametrize(
    ("text", "code"),
    [
        ("Your verification code is 482913. It expires in 10 minutes.", "482913"),
        ("Your verification code is:\n\n482913\n\nIt expires in 10 minutes.", "482913"),
        ("Use this code to sign in\n482 913\nAcme 2026", "482913"),
        ("482913 is your Acme verification code", "482913"),
        ("Enter 7QX4K2 to go on. This passcode works once.", "7QX4K2"),
        ("Your one-time password: 0042", "0042"),
        ("Your code expires in 10 minutes. Call 1800123456 for help.", None),
        ("Your order 482913 has shipped.", None),
        ("Code 482913 or code 771204", None),  # unclear which one
        ("Your verification code will arrive soon.", None),
    ],
)
def test_the_code_is_found_in_an_email(text: str, code: str | None) -> None:
    assert find_code([mail(text)], WORKDAY, "Acme") == code


# The layout of American Express's email, with another name and code.
AMEX = b"""From: Amex Careers <careers@recruitment.amexjobs.example>\r
Subject: Please confirm your identity\r
Date: Wed, 30 Dec 2026 06:53:33 +0000\r
Content-Type: text/html; charset=utf-8\r
\r
<table><tr><td><img src="https://acme.wd1.myworkdayjobs.com/images?imageId=7"> <br><br><table><tr>
<td>Hello Asha,<br><br>Before you get started with your application, please confirm your identity
using the one-time passcode below:<br><br>
             481592<br>
             This code will expire in 10 minutes.<br><br>
<a href="https://www.amex.example/careers/">Careers</a></td></tr></table></td></tr></table>"""


def test_an_email_that_names_the_very_page_is_from_there() -> None:
    found = read_mail(AMEX)
    assert found
    assert find_code([found], WORKDAY, "Somebody Else", 6) == "481592"
    other = "https://bolt.wd1.myworkdayjobs.com/Careers/login"
    assert find_code([found], other, "Somebody Else", 6) is None


def test_the_newest_code_with_the_right_length_counts() -> None:
    mails = [mail("Your code is 111111", minutes=1), mail("Your code is 222222", minutes=2)]
    assert find_code(mails, WORKDAY, "Acme") == "222222"
    assert find_code(mails, WORKDAY, "Acme", length=4) is None


@pytest.mark.parametrize(
    ("sender", "url", "company", "is_theirs"),
    [
        ("no-reply@mail.acme.com", "https://careers.acme.com/login", "", True),
        ("acme@myworkday.com", WORKDAY, "Acme", True),
        ("careers@acme.com", WORKDAY, "Acme Pvt Ltd", True),
        ("no-reply@workflow.mail.us2.cloud.oracle.com", "https://x.fa.oraclecloud.com/a", "", True),
        # A page must not get a code that opens an account somewhere else.
        ("security-noreply@linkedin.com", "https://evil.example/login", "LinkedIn", False),
        ("security-noreply@linkedin.com", WORKDAY, "LinkedIn", False),
        ("no-reply@accounts.google.com", WORKDAY, "Acme", False),
        ("careers@acme.com", "https://evil.example/login", "Acme", False),
        ("no-reply@acme.com.evil.example", WORKDAY, "Acme", False),
        ("security-noreply@linkedin.com", "https://www.linkedin.com/checkpoint", "", True),
        # Companies seldom write their name just like the address of their emails.
        ("careers@recruitment.americanexpress.com", WORKDAY, "American Express India", True),
        ("jobs@acmecareers.com", WORKDAY, "Acme", True),
        ("jobs@tata.com", WORKDAY, "Tata Consultancy Services", True),
        ("jobs@ta.com", WORKDAY, "Tata Consultancy Services", False),
        ("careers@acme.com", WORKDAY, "Ac", False),
    ],
)
def test_only_emails_from_the_same_site_count(
    sender: str, url: str, company: str, is_theirs: bool
) -> None:
    assert is_from_site(sender, url, company) is is_theirs
    found = find_code([mail("Your code is 482913", sender)], url, company)
    assert found == ("482913" if is_theirs else None)


B2C = "https://acmeprejoiner.b2clogin.com/acmeprejoiner.onmicrosoft.com/oauth2/v2.0/authorize"
MICROSOFT = "msonlineservicesteam@microsoftonline.com"


@pytest.mark.parametrize(
    ("name", "sender", "url", "company", "is_theirs"),
    [
        ("Microsoft on behalf of Acme", MICROSOFT, B2C, "Acme Solutions Pvt Ltd", True),
        ("Microsoft on behalf of Solutions", MICROSOFT, B2C, "Acme Solutions Pvt Ltd", False),
        ("Microsoft on behalf of Acme", MICROSOFT, B2C, "Acme", True),
        ("Microsoft on behalf of Acme Careers", MICROSOFT, B2C, "Acme Pvt Ltd", True),
        ("Microsoft on behalf of AcmePreJoiner", MICROSOFT, B2C, "", True),
        ("Microsoft on behalf of Acme", MICROSOFT, "https://careers.acme.com/login", "Acme", True),
        # The codes of other companies come from the same address.
        ("Microsoft on behalf of Bolt", MICROSOFT, B2C, "Acme", False),
        ("Microsoft on behalf of Acmeville", MICROSOFT, B2C, "Acme", False),
        ("Microsoft on behalf of Bolt", MICROSOFT, B2C, "", False),
        ("Microsoft on behalf of Acme", MICROSOFT, "https://evil.example/login", "Acme", False),
        ("Microsoft on behalf of Acme", MICROSOFT, WORKDAY, "Acme", False),
        # The user's own Microsoft account has other senders, and its codes open everything.
        ("Microsoft account team", "account-security-noreply@accountprotection.microsoft.com")
        + (B2C, "Acme", False),
        ("Microsoft on behalf of Acme", "msonline@microsoftonline.com.evil.example", B2C)
        + ("Acme", False),
    ],
)
def test_a_login_services_email_must_name_the_company(
    name: str, sender: str, url: str, company: str, is_theirs: bool
) -> None:
    found = replace(mail("Your code is: 482913", sender, "Email verification code"))
    found = replace(found, sender_name=name)
    assert find_code([found], url, company) == ("482913" if is_theirs else None)
    other = describe_other_code([found], url, company)
    assert bool(other) is not is_theirs


CUSTOM = "https://b2clogin17.b2clogin.com/careers.acme.com/B2C_1A_SignIn/oauth2/v2.0/authorize"


@pytest.mark.parametrize(
    ("sender", "url", "company", "is_theirs"),
    [
        # The address in the path is one that the login service checked.
        ("no-reply@mail.acme.com", CUSTOM, "", True),
        ("no-reply@mail.acme.com", B2C, "Acme", False),
        ("no-reply@mail.acme.com", "https://evil.example/careers.acme.com/login", "Acme", False),
        ("no-reply@bolt.com", CUSTOM, "Bolt", False),
        # A company can have several addresses.
        ("no-reply@acme.com", "https://careers.acme.in/login", "Acme India Pvt Ltd", True),
        ("no-reply@acme-mail.com", "https://careers.acme.in/login", "Acme", False),
        ("no-reply@google.com", "https://careers.google.in/login", "Google", False),
    ],
)
def test_a_companys_own_email_counts_at_its_login(
    sender: str, url: str, company: str, is_theirs: bool
) -> None:
    found = find_code([mail("Your code is 482913", sender)], url, company)
    assert found == ("482913" if is_theirs else None)


JOBS = "Your code for your candidate account is 482913"


@pytest.mark.parametrize(
    ("text", "sender", "url", "is_trusted", "is_likely"),
    [
        ("Your code is 482913", "post@mailer.example", WORKDAY, True, True),
        ("Your Acme code is 482913", "post@mailer.example", B2C, False, False),
        (f"{JOBS} at Acme", "post@mailer.example", "https://odd.example/login", False, True),
        ("Your code is 482913", "post@mailer.example", "https://odd.example/login", False, False),
        ("Your Acme code is 482913", "post@acme.com", "https://odd.example/login", False, False),
        (JOBS, "post@mailer.example", "https://careers.acme.com/login", False, True),
        ("Your Acme code is 482913", "post@mailer.example", CUSTOM, False, True),
        # Never what moves money, opens an account again, or belongs to another account.
        ("Code 482913 for your payment", "post@mailer.example", WORKDAY, True, False),
        ("Code 482913 to reset your password", "post@mailer.example", WORKDAY, True, False),
        (f"{JOBS} at Acme", "no-reply@accounts.google.com", WORKDAY, True, False),
        (f"{JOBS} at Acme", "security@linkedin.com", WORKDAY, True, False),
    ],
)
def test_a_code_that_fits_is_told_from_one_of_another_account(
    text: str, sender: str, url: str, is_trusted: bool, is_likely: bool
) -> None:
    found = find_likely_code([mail(text, sender)], url, "Acme", 6, is_trusted=is_trusted)
    assert (found[1] if found else None) == ("482913" if is_likely else None)
    assert found is None or "482913" not in found[0]


@pytest.mark.parametrize(
    ("host", "company", "is_named"),
    [
        ("careers.acme.com", "Acme Pvt Ltd", True),
        ("jobs.tata.com", "Tata Consultancy Services", True),
        ("www.tcs.com", "Tata Consultancy Services", True),
        ("larsentoubro.com", "Larsen & Toubro Limited", True),
        ("acme-careers.com", "Acme", False),  # anybody can have that
        ("acme.evil.example", "Acme", False),
        ("global.com", "Global Logic", False),
        ("acme.com", "", False),
    ],
)
def test_an_address_under_the_companys_name(host: str, company: str, is_named: bool) -> None:
    assert names_company(host, company) is is_named


def test_the_customer_of_a_login_service_is_in_the_path() -> None:
    assert login_customer(CUSTOM) == "careers.acme.com"
    assert login_customer(B2C) == ""
    assert login_customer("https://evil.example/careers.acme.com/login") == ""
    assert login_customer("") == ""


def test_an_uncertain_email_is_named_without_its_code() -> None:
    found = replace(
        mail("Your code is 482913", MICROSOFT, "Bolt code: 482913 or AB12C"),
        sender_name="Microsoft on behalf of Bolt",
    )
    other = describe_other_code([found, mail("News")], B2C, "Acme")
    assert other == '"Bolt code: \u2026 or \u2026" from Microsoft on behalf of Bolt'
    assert describe_other_code([mail("News")], B2C, "Acme") == ""


def test_a_link_must_lead_back_to_the_same_employer() -> None:
    good = "https://acme.wd1.myworkdayjobs.com/Careers/activate/abc123"
    others = (
        "http://acme.wd1.myworkdayjobs.com/activate/abc",
        "https://acme.wd1.myworkdayjobs.com/",
        "https://acme.wd1.myworkdayjobs.com/privacy",
        "https://other.wd1.myworkdayjobs.com/activate/abc",
        "https://acme.wd1.myworkdayjobs.com.evil.example/activate/abc",
    )
    text = "Please verify your email address."
    assert find_link([mail(text, links=(*others, good))], WORKDAY, "Acme") == good
    assert find_link([mail(text, links=others)], WORKDAY, "Acme") is None
    assert find_link([mail("New jobs for you", links=(good,))], WORKDAY, "Acme") is None
    assert find_link([mail(text, "x@evil.example", links=(good,))], WORKDAY, "Acme") is None


def test_links_are_read_from_both_kinds_of_text() -> None:
    message = EmailMessage()
    message["From"], message["Date"] = "a@b.co", "Tue, 29 Dec 2026 10:00:00 +0000"
    message.set_content("Open https://b.co/verify?a=1&b=2 now.")
    found = read_mail(message.as_bytes())
    assert found
    assert found.links == ("https://b.co/verify?a=1&b=2",)
    message.add_alternative('<a href="https://b.co/verify?a=1&amp;b=2">Verify</a>', subtype="html")
    found = read_mail(message.as_bytes())
    assert found
    assert found.links == ("https://b.co/verify?a=1&b=2",)


def test_the_record_of_a_login_leaves_out_other_emails_and_codes() -> None:
    found = read_mail(AMEX)
    assert found
    record = describe_for_log(found, WORKDAY, "Acme")
    assert "from this site: yes, one code: yes" in record
    assert "481592" not in record
    private = replace(
        found, subject="Your blood test", text="See you", sender_address="a@clinic.in"
    )
    assert describe_for_log(private, WORKDAY, "Acme") == "from clinic.in, not about a code"
