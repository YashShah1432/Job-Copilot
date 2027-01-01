"""Find the code or link that a site emails to check an address. Reads only what it is given."""

import re
from collections.abc import Iterable, Iterator
from urllib.parse import urlsplit

from job_copilot.core.job_url import (
    PORTAL_DOMAINS,
    belongs_to,
    employer_host,
    identify_site,
    main_domain,
)
from job_copilot.core.jobs import normalise_company
from job_copilot.core.mailbox import Mail
from job_copilot.core.site_login import (
    ACCOUNT_SYSTEMS,
    is_for_other_account,
    login_customer,
    names_company,
)
from job_copilot.core.text import contains_phrase, normalise

_CODE = r"(?=[A-Z0-9]*\d)[A-Z0-9]{4,10}|\d{3}[ -]\d{3}|\d{4}[ -]\d{4}"
_NAMED = r"(?:code|otp|passcode|password|pin)"
_CODES = (
    # "Your verification code is 123456", also with the code on a line of its own.
    re.compile(rf"(?i:\b{_NAMED}\b)[^\d\n]{{0,60}}?(?:\n\s*)?[:\s]\s*\b({_CODE})\b(?![.,]\d)"),
    re.compile(rf"\b({_CODE})\b[ \t]*(?i:is|as) (?i:your|the)\b[^\n]{{0,40}}(?i:\b{_NAMED}\b)"),
    re.compile(rf"(?i:\b(?:enter|use|type))[ \t]+\b({_CODE})\b"),
    # Somewhere on a line of its own.
    re.compile(rf"^[ \t]*({_CODE})[ \t]*$", re.MULTILINE),
)
_ABOUT_CODE = re.compile(rf"\b{_NAMED}\b", re.IGNORECASE)
_CONFIRMS = re.compile(
    r"\b(?:verify|verification|confirm\w*|activat\w+|validat\w+)\b", re.IGNORECASE
)
_FOR_LOGIN = re.compile(
    r"\b(?:one[- ]time|otp|pass ?code|(?:verification|security|access|login) code"
    r"|(?:log|sign)[- ]?in with"
    r"|(?:verify|confirm|activate|validate) (?:your |the )?(?:identity|e-?mail|account))",
    re.IGNORECASE,
)
# Login services on which anybody can open a page, and the address that sends the codes of all their
# customers. Such an email only counts if it names the company, or the very address of the login.
_LOGIN_SERVICES = {
    "b2clogin.com": ("microsoftonline.com",),
    "ciamlogin.com": ("microsoftonline.com",),
}
# Codes that move money or open an account again. They are never taken without asking.
_RISKY = re.compile(
    r"\b(?:transaction|payments?|pay|upi|net ?banking|debit|credit|bank|wallet|withdraw\w*|transfer"
    r"|beneficiary|aadhaar|(?:reset|change|forgot\w*) (?:your |the )?password|password reset)\b",
    re.IGNORECASE,
)
_ABOUT_JOBS = re.compile(
    r"\b(?:careers?|candidates?|recruit\w*|hiring|talent|applicants?|(?:your|job|an) applications?"
    r"|jobs?|vacanc\w+)\b",
    re.IGNORECASE,
)
_ON_BEHALF = re.compile(r"^.*\bon behalf of\b", re.IGNORECASE)
_LEADS_ELSEWHERE = re.compile(r"unsubscribe|privacy|terms|preferences|help|support", re.I)


def find_code(mails: Iterable[Mail], url: str, company: str, length: int = 0) -> str | None:
    """The code in the newest email that the site at `url` sent, if exactly one can be meant.

    `length` is how many characters the page has room for, or 0 if it does not say.
    """
    codes = (_code_in(mail, length) for mail in _from_site(mails, url, company))
    return next((code for code in codes if code), None)


def find_likely_code(
    mails: Iterable[Mail], url: str, company: str, length: int = 0, *, is_trusted: bool = False
) -> tuple[str, str] | None:
    """The newest email whose code fits although its sender is not known, and that code.

    `is_trusted` is for a page that cannot be a trap: a known system, or a site that the user
    allowed. Another page could ask for the code of some account the user has elsewhere, so there
    the email itself must show that it is about this company or an application.
    """
    host = employer_host(url)
    for about, mail, code in _doubtful(mails, url, company, length):
        said = f"{mail.sender_name}\n{mail.subject}\n{mail.text}"
        if _RISKY.search(said):
            continue
        name = normalise_company(company)
        is_named = names_company(mail.sender_address.rpartition("@")[2], company) or (
            len(name) >= 3 and contains_phrase(normalise(said), name)
        )
        is_about_jobs = bool(_ABOUT_JOBS.search(said))
        is_theirs = names_company(login_customer(url) or host, company)
        if is_trusted or is_named + is_about_jobs + is_theirs >= 2:
            return about, code
    return None


def find_doubtful_code(
    mails: Iterable[Mail], url: str, company: str, length: int = 0
) -> tuple[str, str] | None:
    """The newest email with a code whose sender may not be this site, and that code.

    Only the user can tell. Never one that opens an account the user has somewhere else.
    """
    found = _doubtful(mails, url, company, length)
    return next(((about, code) for about, _, code in found), None)


def _doubtful(
    mails: Iterable[Mail], url: str, company: str, length: int
) -> Iterator[tuple[str, Mail, str]]:
    for mail in sorted(mails, key=lambda mail: mail.received_at, reverse=True):
        domain = mail.sender_address.rpartition("@")[2].casefold()
        address = f"https://{domain}/"
        is_other = is_for_other_account(address) or identify_site(address) in PORTAL_DOMAINS
        if mail.is_bulk or is_other or _is_from_site(mail, url, company):
            continue
        if code := _code_in(mail, length):
            yield f"{_without_codes(mail)} ({domain})", mail, code


def describe_for_log(mail: Mail, url: str, company: str) -> str:
    """Why an email counted or not. Says nothing of those that are not about a code."""
    domain = mail.sender_address.rpartition("@")[2]
    if not _ABOUT_CODE.search(f"{mail.subject}\n{mail.text}"):
        return f"from {domain}, not about a code"
    is_from_site = "yes" if _is_from_site(mail, url, company) else "no"
    has_code = "yes" if _code_in(mail, 0) else "no"
    return (
        f"{_without_codes(mail)} ({domain}), from this site: {is_from_site}, one code: {has_code}"
    )


def is_for_login(mail: Mail) -> bool:
    """Whether an email only wants to know who the user is. It says nothing of an application."""
    if _FOR_LOGIN.search(mail.subject):
        return True
    has_code = any(pattern.search(mail.text) for pattern in _CODES)
    return has_code and bool(_FOR_LOGIN.search(mail.text))


def _code_in(mail: Mail, length: int) -> str | None:
    text = f"{mail.subject}\n{mail.text}"
    if not _ABOUT_CODE.search(text):
        return None
    for pattern in _CODES:
        found = {re.sub(r"[ -]", "", code) for code in pattern.findall(text)}
        fits = {code for code in found if not length or len(code) == length}
        if fits:  # if there are several, none is certain
            return fits.pop() if len(fits) == 1 else None
    return None


def _without_codes(mail: Mail) -> str:
    return re.sub(r"\w*\d\w*", "\u2026", f'"{mail.subject}" from {mail.sender}')[:150]


def find_link(mails: Iterable[Mail], url: str, company: str) -> str | None:
    """The link that confirms an account. Only one that leads back to the very same site."""
    host = employer_host(url)
    for mail in _from_site(mails, url, company):
        if mail.is_spam or not _CONFIRMS.search(f"{mail.subject}\n{mail.text}"):
            continue
        for link in mail.links:
            parts = urlsplit(link)
            is_same = parts.scheme == "https" and (parts.hostname or "").casefold() == host
            if is_same and len(parts.path) > 1 and not _LEADS_ELSEWHERE.search(parts.path):
                return link
    return None


def describe_other_code(mails: Iterable[Mail], url: str, company: str) -> str:
    """The email that may have the code, but is not certain to be from this site. Without it."""
    for mail in sorted(mails, key=lambda mail: mail.received_at, reverse=True):
        is_code = _ABOUT_CODE.search(mail.subject) and not _is_from_site(mail, url, company)
        if is_code:
            return _without_codes(mail)
    return ""


def _from_site(mails: Iterable[Mail], url: str, company: str) -> list[Mail]:
    found = [mail for mail in mails if _is_from_site(mail, url, company)]
    return sorted(found, key=lambda mail: mail.received_at, reverse=True)


def _is_from_site(mail: Mail, url: str, company: str) -> bool:
    return (
        is_from_site(mail.sender_address, url, company)
        or _is_on_behalf(mail, url, company)
        or _shows_address(mail, url)
    )


def _shows_address(mail: Mail, url: str) -> bool:
    """Whether the email has a link or picture of the very site, such as the company's logo.

    An email with the code for another account of the user would not have that.
    """
    domain = mail.sender_address.rpartition("@")[2].casefold()
    is_other = is_for_other_account(f"https://{domain}/")
    return employer_host(url) in mail.hosts and not is_other


def _is_on_behalf(mail: Mail, url: str, company: str) -> bool:
    """Whether a login service sent it for this login: "Microsoft on behalf of Acme"."""
    host, sender = employer_host(url), mail.sender_address.rpartition("@")[2].casefold()
    own = main_domain(host).split(".")[0]
    name = normalise_company(company)
    services = [service for service in _LOGIN_SERVICES if belongs_to(host, service)]
    # A company can also show the service's login at its own address.
    is_own_address = len(own) >= 3 and own == name.replace(" ", "")
    if not (services or is_own_address):
        return False
    senders = [d for s in services or _LOGIN_SERVICES for d in _LOGIN_SERVICES[s]]
    if not any(belongs_to(sender, domain) for domain in senders):
        return False
    said = normalise(f"{mail.sender_name} {mail.subject} {mail.text}")
    if len(name) >= 3 and contains_phrase(said, name):
        return True
    # "On behalf of Acme" is enough for Acme Solutions.
    customer_name = normalise_company(_ON_BEHALF.sub("", mail.sender_name))
    is_short = len(customer_name) >= 4 and f"{name} ".startswith(f"{customer_name} ")
    if _ON_BEHALF.search(mail.sender_name) and is_short:
        return True
    # The login's own address starts with the customer's name there: acmecareers.b2clogin.com.
    customer = host.split(".")[0]
    return bool(services) and len(customer) >= 5 and customer in said.replace(" ", "")


def is_from_site(sender: str, url: str, company: str) -> bool:
    """Whether an email comes from the site that asks for its code.

    Otherwise a page could ask for a code that opens the user's account somewhere else.
    """
    host, domain = employer_host(url), sender.rpartition("@")[2].casefold()
    if main_domain(domain) == main_domain(host):
        return True
    for names in PORTAL_DOMAINS.values():
        if any(belongs_to(domain, name) for name in names):
            return any(belongs_to(host, name) for name in names)
    if is_for_other_account(f"https://{domain}/"):
        return False
    customer = login_customer(url)
    if customer and main_domain(customer) == main_domain(domain):
        return True
    if names_company(customer or host, company) and names_company(domain, company):
        return True  # such as acme.in and acme.com
    system = next((name for name in ACCOUNT_SYSTEMS if belongs_to(host, name)), None)
    if system is None:
        return False
    if any(belongs_to(domain, name) for name in ACCOUNT_SYSTEMS[system]):
        return True
    # Employers on a shared system may send their own emails.
    name, sent_by = normalise_company(company).replace(" ", ""), main_domain(domain).split(".")[0]
    if min(len(name), len(sent_by)) < 3:
        return False
    # "Tata Consultancy Services" at tata.com, or "Acme" at acmecareers.com.
    is_part = name.startswith(sent_by) or sent_by.startswith(name)
    return name == sent_by or (is_part and min(len(name), len(sent_by)) >= 4)
