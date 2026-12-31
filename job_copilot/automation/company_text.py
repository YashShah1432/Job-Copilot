"""The description on the company's own page, for a job that a portal only passes on.

Portals often show a shorter text, without the years or skills that the company asks for.
"""

import re
from urllib.parse import urlsplit, urlunsplit

from playwright.sync_api import BrowserContext, Error

from job_copilot.automation.assistant import (
    close_cookie_notice,
    is_unreachable,
    open_page,
    wait_until_shown,
)
from job_copilot.automation.browser import current_page
from job_copilot.automation.ending import How, describe, lost_job, steady_ending
from job_copilot.automation.job_page import (
    MAX_TEXT,
    JobClosedError,
    JobPageError,
    is_description,
    main_text,
    read_job,
)
from job_copilot.core.filters import title_words
from job_copilot.core.text import normalise

SHORT_TEXT = 1_500
OPEN_TIMEOUT_MS = 20_000
_FORM_STEP = re.compile(
    r"/(?:apply|application)(?:/(?:email|manually|auto\w*|use\w*|start|new|\d+))?/?$", re.I
)
_YEARS = re.compile(r"\b\d{1,2}\s*(?:\+|-|–|to)?\s*(?:\d{1,2}\s*)?\+?\s*(?:years?|yrs?)\b", re.I)


def posting_address(address: str) -> str:
    """The page with the description. Portals often link straight to the form."""
    parts = urlsplit(address)
    return urlunsplit(parts._replace(path=_FORM_STEP.sub("", parts.path) or "/"))


def read_company_text(context: BrowserContext, address: str, title: str) -> str:
    """Read it in a tab of its own.

    Raises JobClosedError if the company does not look for anybody any more, and JobPageError if
    its page cannot be read.
    """
    tab = context.new_page()
    tab.set_default_navigation_timeout(OPEN_TIMEOUT_MS)
    closed: JobClosedError | None = None
    unreadable: JobPageError | None = None
    try:
        for link in dict.fromkeys((posting_address(address), address)):
            try:
                return _read(context, link, title)
            except JobClosedError as error:  # or just no such page without the last step
                closed = error
            except JobPageError as error:
                unreadable = unreadable or error
            except Error as error:
                if tab.is_closed():
                    raise
                unreadable = JobPageError("The company's page did not open.")
                if is_unreachable(error):
                    break
    finally:
        if not tab.is_closed():
            tab.close()
    raise unreadable or closed or JobPageError("The company's page could not be read.")


def _read(context: BrowserContext, link: str, title: str) -> str:
    problem = open_page(context, link)
    if problem:
        ending = steady_ending(current_page(context), by_words=True)
        if ending and ending.how is How.BLOCKED:
            raise JobPageError(f"On the company's page: {describe(ending)}.")
        raise JobPageError("The company's page asks for a login or a check.")
    wait_until_shown(context)
    page = current_page(context)
    if ending := lost_job(page, link) or steady_ending(page, by_words=True):
        kind = JobClosedError if ending.how is How.CLOSED else JobPageError
        raise kind(f"On the company's page: {describe(ending)}")
    close_cookie_notice(page)
    text = ""
    try:
        text = read_job(page, page.url).description
    except JobClosedError:
        raise
    except JobPageError:
        pass  # a page of its own kind
    # Some only give search engines a summary, or leave out what the job asks for.
    if len(text) < SHORT_TEXT or not _YEARS.search(text):
        text = max(text, main_text(page), key=len)
    if not is_description(text):
        raise JobPageError("The company's page shows no description.")
    # A redirect can lead to a list of jobs or to another job.
    words, shown = title_words(title), title_words(f"{page.title()} {text}")
    if words and len(words & shown) / len(words) < 0.6:
        raise JobPageError("The company's page is about something else.")
    return text[:MAX_TEXT]


def joined(portal_text: str, company_text: str) -> str:
    """The company's text, with what only the portal says. The company's own words come first."""
    known = set(normalise(company_text).split())
    has_years = bool(_YEARS.search(company_text))
    extra = []
    for line in portal_text.splitlines():
        words = normalise(line).split()
        is_new = sum(word not in known for word in words) > len(words) * 0.3
        if is_new and not (has_years and _YEARS.search(line)):
            extra.append(line.strip())
    if not extra:
        return company_text
    return f"{company_text}\n\nAlso on the job portal:\n" + "\n".join(extra)
