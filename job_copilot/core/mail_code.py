"""Find the code or link that a site emails to check an address. Reads only what it is given."""

import re
from collections.abc import Iterable
from urllib.parse import urlsplit

from job_copilot.core.job_url import PORTAL_DOMAINS, belongs_to, employer_host, main_domain
from job_copilot.core.jobs import normalise_company
from job_copilot.core.mailbox import Mail
from job_copilot.core.site_login import ACCOUNT_SYSTEMS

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
_LEADS_ELSEWHERE = re.compile(r"unsubscribe|privacy|terms|preferences|help|support", re.I)


def find_code(mails: Iterable[Mail], url: str, company: str, length: int = 0) -> str | None:
    """The code in the newest email that the site at `url` sent, if exactly one can be meant.

    `length` is how many characters the page has room for, or 0 if it does not say.
    """
    for mail in _from_site(mails, url, company):
        text = f"{mail.subject}\n{mail.text}"
        if not _ABOUT_CODE.search(text):
            continue
        for pattern in _CODES:
            found = {re.sub(r"[ -]", "", code) for code in pattern.findall(text)}
            fits = {code for code in found if not length or len(code) == length}
            if len(fits) == 1:
                return fits.pop()
            if fits:  # several, so none is certain
                break
    return None


def find_link(mails: Iterable[Mail], url: str, company: str) -> str | None:
    """The link that confirms an account. Only one that leads back to the very same site."""
    host = employer_host(url)
    for mail in _from_site(mails, url, company):
        if not _CONFIRMS.search(f"{mail.subject}\n{mail.text}"):
            continue
        for link in mail.links:
            parts = urlsplit(link)
            is_same = parts.scheme == "https" and (parts.hostname or "").casefold() == host
            if is_same and len(parts.path) > 1 and not _LEADS_ELSEWHERE.search(parts.path):
                return link
    return None


def _from_site(mails: Iterable[Mail], url: str, company: str) -> list[Mail]:
    found = [mail for mail in mails if is_from_site(mail.sender_address, url, company)]
    return sorted(found, key=lambda mail: mail.received_at, reverse=True)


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
    system = next((name for name in ACCOUNT_SYSTEMS if belongs_to(host, name)), None)
    if system is None:
        return False
    if any(belongs_to(domain, name) for name in ACCOUNT_SYSTEMS[system]):
        return True
    # Employers on a shared system may send their own emails.
    name = normalise_company(company).replace(" ", "")
    return len(name) >= 3 and main_domain(domain).split(".")[0] == name
