"""Read the job shown on a page: from the data sites publish for search engines, or its text."""

import contextlib
import json
import re
import time
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from datetime import time as clock
from typing import Any
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import BrowserContext, Error, Page, Response

from job_copilot.automation.ending import How, describe, page_ending, portal_gone
from job_copilot.core.company_boards import smartrecruiters_mode, smartrecruiters_text
from job_copilot.core.filters import work_mode
from job_copilot.core.job_types import as_text, types_named
from job_copilot.core.job_url import (
    LOGIN_HOSTS,
    PORTAL_DOMAINS,
    employer_host,
    external_id_from_url,
    identify_site,
)
from job_copilot.core.jobs import JobPosting
from job_copilot.core.text import html_to_text, normalise

# Only shown to visitors who are not logged in.
_INVITATIONS = {
    "linkedin": "Join now",
    "naukri": "Register",
    "hirist": "Login",
    "instahyre": "Login",
    "cutshort": "Candidate login",
    "indeed": "Sign in",
    "unstop": "Login",
    "ycombinator": "Log in",
}
_LOGIN_STEP = re.compile(r"/(?:n?login|log-in|sign-?in|authwall|checkpoint|uas|auth)\b", re.I)
# "1 day ago" means yesterday here. Elsewhere it means 24 to 48 hours ago.
_COUNTS_CALENDAR_DAYS = {"naukri", "hirist"}
# These publish the needed experience as a number, which their description may leave out.
_PUBLISHES_MONTHS = {"hirist", "instahyre", "cutshort", "unstop"}
# Pages often load the description after everything else.
JOB_WAIT_SECONDS = 10
MAX_TEXT = 20_000
GONE_SECONDS = 2.0
# Hirist first shows every page as it does to visitors.
LOGIN_CHECK_SECONDS = 5

# Read on real closed jobs: LinkedIn, Naukri, Foundit, Unstop, Internshala, Weekday, Y Combinator.
_KIND = r"(?:job|internship|opportunity|position|role|opening|vacancy|posting|listing)"
_CLOSED = re.compile(
    r"no longer accepting (?:new )?applications"
    r"|not accepting (?:any more |new )?applications"
    r"(?! (?:from|by|via|through|without|outside|sent|over|on)\b)"
    rf"|this {_KIND}(?: posting| listing)? (?:has (?:expired|been (?:closed|filled(?! with)))"
    r"|is (?:no longer (?:available|active|open)|(?:now )?(?:closed(?! to)|expired|inactive)))"
    rf"|{_KIND} you (?:are|were) (?:looking for|trying to view) (?:is|has|was) (?:been )?expired"
    rf"|applications? (?:are|is|have|has)(?: been| now)? closed for this {_KIND}"
    r"|the page you are looking for doesn['\u2019]t exist"
    r"|the job(?: description you are trying to view)? is no longer available"
    r"|the job posting is not available anymore"
    r"|^\s*(?:applications?|registrations?|hiring) closed\s*$",
    re.I | re.M,
)
# Portals and employers try out their listings with made-up companies such as "Test_Flipkart".
_TEST_POSTING = re.compile(r"(?:\bat|\bCompany Name:)\s+Test_[A-Z]\w+")
_YEARS = re.compile(r"\d\s*\+?\s*(?:-|–|to)?\s*\d*\s*\+?\s*(?:years?|yrs?)\b", re.I)
_NAUKRI_YEARS = re.compile(r"(\d+ to \d+ years) of experience\s*$", re.I)
# Cutshort's job data has only the first city. The page title has them all.
_CUTSHORT_CITIES = re.compile(r" job in (.+?)(?: \(Remote friendly\))? \| Cutshort\s*$")
# What Indeed's search page knows about the job shown beside the results.
_INDEED_JOB = """() => {
  const body = window._initialData?.autoOpenTwoPaneViewjobResponse?.body;
  const job = body?.jobInfoWrapperModel?.jobInfoModel, head = job?.jobInfoHeaderModel;
  return head && {
    number: body.jobKey, title: head.jobTitle, company: head.companyName,
    location: head.formattedLocation, mode: head.remoteWorkModel?.type,
    description: job.sanitizedJobDescription, pay: body.salaryInfoModel?.salaryText,
    age: body.hiringInsightsModel?.age,
  };
}"""
_INDEED_MODES = {"REMOTE_ALWAYS": "Remote", "REMOTE_HYBRID": "Hybrid"}
# Greenhouse's public list of the jobs a company has on its board.
_GREENHOUSE = "https://boards-api.greenhouse.io/v1/boards/{}/jobs/{}"
_SMARTRECRUITERS = "https://api.smartrecruiters.com/v1/companies/{}/postings/{}"
# Unstop's public data about a job, at an address that its robots.txt opens to programs.
_UNSTOP = "https://unstop.com/api/public/competition/{}"
# LinkedIn sends its users to a company's page through an address of its own.
_LINKEDIN_EXIT = "a[href*='/safety/go/?']"
_LINKEDIN_EASY = "[aria-label^='Easy Apply']"
LINK_WAIT_MS = 3000
# What Naukri's page loads about the job it shows.
_NAUKRI_DATA = re.compile(r"naukri\.com/jobapi/v\d+/job/(\d+)(?:\?|$)")
_READ_DATA = """async address => {
  const answer = await fetch(address, {signal: AbortSignal.timeout(10_000)});
  return answer.ok ? answer.json() : null;
}"""
# On a company's own site, the board's name is only in the address of the embedded form or script.
_EMBEDDED_BOARD = re.compile(r"\.greenhouse\.io/embed/[^?]*\?(?:[^#]*&)?for=([\w-]+)")
# Headings around the description on pages that publish no job data.
_START = re.compile(r"^(?:about the job|job description|about the role)$", re.I)
_END = re.compile(
    r"^(?:about the company|set alert for similar jobs|similar jobs|more jobs|people also viewed"
    r"|job search faster with premium.*|apply for this job|create a job alert)$",
    re.I,
)


# At least two of these are in every description, but not in a list of jobs or a login.
_ABOUT_WORK = re.compile(
    r"\b(?:responsibilit\w+|requirements?|qualifications?|experience|skills?|you will|you'll"
    r"|what you|about the (?:role|job|team)|job description|degree|duties)\b",
    re.I,
)
MIN_TEXT = 500  # characters; a shorter text is a menu or a notice
# What surrounds the text is left out. Nothing on the page is changed.
_MAIN_TEXT = """() => {
  const around = 'nav, header, footer, aside, form, dialog, script, style, noscript, [role=dialog],'
    + ' [role=navigation], [role=banner], [role=contentinfo], [class*=cookie i], [id*=cookie i]';
  const text = box => {
    const lines = [];
    const walk = document.createTreeWalker(box, NodeFilter.SHOW_TEXT);
    let block = null;
    while (walk.nextNode()) {
      const parent = walk.currentNode.parentElement, words = walk.currentNode.data.trim();
      if (!words || !parent.checkVisibility() || parent.closest(around)) continue;
      const own = parent.closest('p, li, div, td, h1, h2, h3, h4, h5, section, article');
      if (own === block && lines.length) lines[lines.length - 1] += ' ' + words;
      else lines.push(words);
      block = own;
    }
    return lines.join('\\n');
  };
  const boxes = [...document.querySelectorAll('main, [role=main], article')].map(text);
  return boxes.sort((a, b) => b.length - a.length)[0] || text(document.body);
}"""
_OTHER_JOBS = re.compile(
    r"^\s*(?:similar|related|recommended|other|more) (?:jobs|roles|positions|openings)\W*$",
    re.I | re.M,
)
# How a page names its job for links that are shared.
_SHARED_TITLES = "meta[property='og:title'], meta[name=title]"
_HEADINGS = "h1:visible, h2:visible, [role=heading]:visible"
_CAREERS = re.compile(r"\W*\b(?:careers?|jobs?)\b.*$", re.I)
_SITE_OF_CAREERS = re.compile(r"(?:www|(?:my)?careers?|jobs?|jobsearch|apply|recruit\w*)\d*", re.I)


class JobPageError(Exception):
    """The job could not be read. The message is safe to show."""


class JobClosedError(JobPageError):
    """Nobody can apply to it any more."""


@dataclass(frozen=True)
class JobPage:
    posting: JobPosting
    description: str


def page_address(link: str) -> str:
    """The address to open. LinkedIn search links lead to the job they have selected."""
    site, job_id = identify_site(link), external_id_from_url(link)
    if site == "linkedin" and job_id:
        return f"https://www.linkedin.com/jobs/view/{job_id}/"
    if site == "indeed" and job_id:
        # Its robots.txt rules out /viewjob. The search page shows the same job.
        return f"https://{urlsplit(link).netloc}/jobs?q=engineer&l=India&vjk={job_id}"
    return link


def is_logged_out(page: Page, link: str) -> bool:
    """Whether a portal shows the page as it does to visitors without an account."""
    invitation = _INVITATIONS.get(identify_site(link))
    host = urlsplit(page.url).hostname or ""
    if invitation is None or host.endswith("ycombinator.com"):  # its public pages may never change
        return False
    links = page.locator("a, button, [role=button]").filter(
        has_text=re.compile(rf"^\s*{invitation}\s*$")
    )
    return any(element.is_visible() for element in links.element_handles())


def stays_logged_out(page: Page, link: str) -> bool:
    """Like `is_logged_out`, but gives a page the time to notice that the user is logged in."""
    deadline = time.monotonic() + LOGIN_CHECK_SECONDS
    while is_logged_out(page, link):
        if time.monotonic() > deadline:
            return True
        page.wait_for_timeout(250)
    return False


def needs_login(page: Page, link: str) -> bool:
    """Whether the user still has to log in, including a code or a check the site asks for."""
    address = urlsplit(page.url)
    if address.hostname in LOGIN_HOSTS or _LOGIN_STEP.search(address.path):
        return True
    if is_logged_out(page, link):
        return True
    passwords = page.locator("input[type=password]").element_handles()
    return any(field.is_visible() for field in passwords)


def read_job(page: Page, link: str) -> JobPage:
    deadline = time.monotonic() + JOB_WAIT_SECONDS
    is_portal, gone_since = identify_site(link) in PORTAL_DOMAINS, None
    while True:
        text = page.locator("body").inner_text().replace("\u2019", "'")
        if _CLOSED.search(text):
            raise JobClosedError("This job is closed.")
        job = _from_indeed(page, link) if identify_site(link) == "indeed" else None
        job = job or _from_greenhouse(page, link) or _from_keka(page, link)
        job = job or _from_ycombinator(page, link)
        job = job or _from_smartrecruiters(page, link) or _from_taleo(page, link)
        if job := job or _from_job_data(page, link) or _from_text(page.title(), text, link):
            if _TEST_POSTING.search(job.description):
                raise JobPageError("This is a test posting, not a real job.")
            return job
        gone = portal_gone(page) if is_portal else None
        # Some pages show such words for a moment, before they have loaded the job.
        gone_since = (gone_since or time.monotonic()) if gone else None
        if gone and gone_since and time.monotonic() - gone_since >= GONE_SECONDS:
            raise JobClosedError(describe(gone))
        if time.monotonic() > deadline:
            if ending := page_ending(page):
                kind = JobClosedError if ending.how is How.CLOSED else JobPageError
                raise kind(describe(ending))
            if not is_portal and (job := _from_company(page, link)):
                return job
            raise JobPageError(
                "The job description could not be read from this page. "
                "Copy it into a text file and use --tailor instead."
            )
        page.wait_for_timeout(500)


@contextlib.contextmanager
def loaded_data(context: BrowserContext) -> Iterator[list[Response]]:
    """Keeps what Naukri's page loads about its job, for `company_page`. Asks for nothing itself."""
    answers: list[Response] = []

    def keep(response: Response) -> None:
        if _NAUKRI_DATA.search(response.url):
            answers.append(response)

    context.on("response", keep)
    try:
        yield answers
    finally:
        context.remove_listener("response", keep)


def company_page(page: Page, link: str, loaded: Sequence[Response] = ()) -> str | None:
    """Where the company itself takes applications, for a job that a portal only passes on."""
    portal, number = identify_site(link), external_id_from_url(link)
    try:
        if portal == "unstop" and number:
            data = page.evaluate(_READ_DATA, _UNSTOP.format(number))
            address = data["data"]["competition"]["regn_url"]
        elif portal == "linkedin":
            address = _linkedin_exit(page)
        elif portal == "naukri":
            number = urlsplit(link).path.rstrip("/").rpartition("-")[2]
            about = {_NAUKRI_DATA.findall(answer.url)[0]: answer for answer in loaded}
            address = about[number].json()["jobDetails"]["applyRedirectUrl"]
        else:
            return None
        address = re.sub(r"^http://", "https://", str(address or "").strip(), flags=re.I)
        is_elsewhere = identify_site(address) != portal
    except (Error, KeyError, TypeError, ValueError):  # no answer, or not a usable address
        return None
    return address if is_elsewhere else None


def _linkedin_exit(page: Page) -> str | None:
    """The company's address from LinkedIn's Apply button. Easy Apply has none."""
    page.wait_for_selector(f"{_LINKEDIN_EXIT}, {_LINKEDIN_EASY}", timeout=LINK_WAIT_MS)
    buttons = page.locator(_LINKEDIN_EXIT).filter(has_text=re.compile(r"^\s*Apply\s*$"))
    links: list[str] = buttons.evaluate_all("links => links.map(link => link.href)")
    return parse_qs(urlsplit(links[0]).query)["url"][0] if links else None


def _from_job_data(page: Page, link: str) -> JobPage | None:
    scripts = page.locator("script[type='application/ld+json']").all_text_contents()
    data = next((job for script in scripts for job in _job_postings(script)), None)
    if data is None:
        return None
    description = html_to_text(str(data.get("description") or ""))
    title = html_to_text(str(data.get("title") or ""))
    if not description or not title:
        return None
    # Naukri shows the experience beside the description, not in it.
    site = identify_site(link)
    shown = _NAUKRI_YEARS.search(page.title()) if site == "naukri" else None
    if shown and not _YEARS.search(description):
        description += f"\n\nExperience: {shown[1]}"
    if site in _PUBLISHES_MONTHS and not _YEARS.search(description):
        description += _years_needed(data.get("experienceRequirements"))
    if pay := _pay(data.get("baseSalary")):
        description += f"\n\nPay: {pay}"
    cities = _CUTSHORT_CITIES.search(page.title()) if site == "cutshort" else None
    employer = data.get("hiringOrganization")
    name = html_to_text(
        str((employer.get("name") if isinstance(employer, dict) else employer) or "")
    )
    if name:
        title = title.removeprefix(f"{name} - ")
    location = cities[1] if cities else ", ".join(_cities(data.get("jobLocation")))
    mode = "Remote" if data.get("jobLocationType") == "TELECOMMUTE" else None
    kind = as_text(types_named(data.get("employmentType")))
    if site == "workday":
        # The legal name can come with a country or a number: "India: Acme", "0042 Acme".
        name = re.sub(r"^(?:[A-Z]\w+:|\d+)\s+(?=\S)", "", name)
        # Some leave it empty, but their address starts with it.
        name = name or (urlsplit(link).hostname or "").split(".")[0].capitalize()
        location = ", ".join(_workday_facts(page, "locations")) or location
        mode = mode or work_mode(" ".join(_workday_facts(page, "remoteType")))
    return JobPage(
        # The expiry date is left out: every portal makes up its own, which would hide duplicates.
        JobPosting(
            portal=site,
            url=link,
            title=title,
            company=name,
            location=location,
            work_mode=mode,
            job_type=kind,
            # Only a portal's date shows how fresh the listing is. Company sites often keep the
            # date of the first posting.
            posted_at=_published(data.get("datePosted")) if site in PORTAL_DOMAINS else None,
            is_priority=True,
        ),
        description,
    )


def _from_indeed(page: Page, link: str) -> JobPage | None:
    job = page.evaluate(_INDEED_JOB)
    # Without the job that was asked for, Indeed shows another one.
    if not job or job["number"] != external_id_from_url(link):
        return None
    description = html_to_text(job["description"] or "")
    if not description or not job["title"]:
        return None
    if job["pay"]:
        description += f"\n\nPay: {job['pay']}"
    return JobPage(
        JobPosting(
            portal="indeed",
            url=link,
            title=html_to_text(job["title"]),
            company=html_to_text(job["company"] or ""),
            location=job["location"] or "",
            work_mode=_INDEED_MODES.get(job["mode"]),
            posted_at=posted_time(job["age"] or "", "indeed", datetime.now(UTC)),
            is_priority=True,
        ),
        description,
    )


def _workday_facts(page: Page, name: str) -> list[str]:
    """What Workday lists beside the description, which its job data has only in part."""
    details = page.locator("[data-automation-id=job-posting-details]")
    with contextlib.suppress(Error):  # the data is there before the page is
        details.wait_for(timeout=JOB_WAIT_SECONDS * 1000)
    return details.locator(f"[data-automation-id={name}] dd").all_inner_texts()


def _from_greenhouse(page: Page, link: str) -> JobPage | None:
    """Jobs on Greenhouse's own pages, and on company sites that show them from there."""
    parts = urlsplit(link)
    query = parse_qs(parts.query)
    if identify_site(link) == "greenhouse":
        number = external_id_from_url(link)
        board = query.get("for", [parts.path.strip("/").split("/")[0]])[0]
    else:
        in_path = re.search(r"(\d{6,})/?$", parts.path)
        number = query.get("gh_jid", [in_path and in_path[1]])[0]
        embedded = page.locator("[src*='greenhouse.io/embed/']") if number else None
        sources = [str(item.get_attribute("src")) for item in embedded.all()] if embedded else []
        board = next((found[1] for src in sources if (found := _EMBEDDED_BOARD.search(src))), "")
    if not number or not re.fullmatch(r"\d+", number) or not re.fullmatch(r"[\w-]+", board):
        return None
    job = _ask_greenhouse(page, board, number)
    company = html_to_text(job.get("company_name") or board)
    return JobPage(
        JobPosting(
            portal=identify_site(link),
            url=link,
            title=html_to_text(job["title"]),
            company=re.sub(r"\s+(?:Careers?|Job Board)$", "", company),
            location=(job.get("location") or {}).get("name") or "",
            is_priority=True,
        ),
        html_to_text(job["content"]),
    )


def _ask_greenhouse(page: Page, board: str, number: str) -> dict[str, Any]:
    answer = page.context.request.get(_GREENHOUSE.format(board, number))
    if answer.status == 404:
        raise JobClosedError("This job is closed.")
    job = answer.json() if answer.ok else None
    if not isinstance(job, dict) or not job.get("title") or not job.get("content"):
        raise JobPageError("Greenhouse did not give the job's description. Try again later.")
    return job


def _from_smartrecruiters(page: Page, link: str) -> JobPage | None:
    """SmartRecruiters publishes every job for programs, more reliably than its page shows it."""
    number = external_id_from_url(link)
    if identify_site(link) != "smartrecruiters" or number is None:
        return None
    employer = urlsplit(link).path.strip("/").split("/")[0]
    job = _ask_smartrecruiters(page, employer, number)
    place = job.get("location") or {}
    return JobPage(
        JobPosting(
            portal="smartrecruiters",
            url=link,
            title=html_to_text(job["name"]),
            company=html_to_text((job.get("company") or {}).get("name") or employer),
            # Written "Bengaluru, , India" if there is no state.
            location=re.sub(
                r"(?:,\s*)+", ", ", place.get("fullLocation") or place.get("city") or ""
            ),
            work_mode=smartrecruiters_mode(place),
            job_type=as_text(types_named((job.get("typeOfEmployment") or {}).get("label"))),
            is_priority=True,
        ),
        smartrecruiters_text(job),
    )


def _ask_smartrecruiters(page: Page, employer: str, number: str) -> dict[str, Any]:
    answer = page.context.request.get(_SMARTRECRUITERS.format(employer, number))
    job = answer.json() if answer.ok else {}
    if answer.status == 404 or job.get("active") is False:
        raise JobClosedError("This job is closed.")
    if not job.get("name") or not smartrecruiters_text(job):
        raise JobPageError("SmartRecruiters did not give the job's description. Try again later.")
    return dict(job)


def _from_taleo(page: Page, link: str) -> JobPage | None:
    """Taleo publishes no job data either. The parts of its page have long, but fixed names."""
    if identify_site(link) != "taleo":
        return None

    def text(name: str) -> str:
        found = page.locator(f'[id^="requisitionDescriptionInterface.{name}"]').first
        return found.inner_text().strip() if found.count() else ""

    title, description = text("reqTitleLinkAction"), text("descRequisitionContainer")
    if not title or not description:
        return None
    place = re.search(r"^Primary Location\s*:?\s*(.+)$", description, re.M)
    # Places read "India-Maharashtra-Pune", from large to small.
    location = ", ".join(reversed(re.split(r"\s*-\s*", place[1].strip()))) if place else ""
    return JobPage(
        JobPosting(
            portal="taleo",
            url=link,
            title=title,
            # The employer is only named in the address.
            company=(urlsplit(link).hostname or "").split(".")[0].capitalize(),
            location=location,
            is_priority=True,
        ),
        description,
    )


def _from_keka(page: Page, link: str) -> JobPage | None:
    """Keka publishes no job data, but builds the pages of all employers alike."""
    if identify_site(link) != "keka":
        return None

    def text(selector: str) -> str:
        found = page.locator(selector).first
        return found.inner_text().strip() if found.count() else ""

    title = text(".job-details-container h1")
    description = text(".job-description-container")
    if not title or not description:
        return None
    years = text(".ki-user-tie + span")
    if years and not _YEARS.search(description):
        description += f"\n\nExperience: {years}" + ("" if _YEARS.search(years) else " years")
    # The employer is only named for certain in the links to share the job.
    share = page.locator("a[href*='linkedin.com/shareArticle']").first
    shared = parse_qs(urlsplit(share.get_attribute("href") or "").query) if share.count() else {}
    company, hiring, _ = shared.get("title", [""])[0].partition(" is hiring for ")
    return JobPage(
        JobPosting(
            portal="keka",
            url=link,
            title=title,
            company=html_to_text(company) if hiring else "",
            location=text(".ki-location + span"),
            is_priority=True,
        ),
        description,
    )


def _from_ycombinator(page: Page, link: str) -> JobPage | None:
    """Both of its sites. What they publish for search engines has no place and no experience."""
    if identify_site(link) != "ycombinator":
        return None
    if page.get_by_text("Page not found", exact=True).count():
        raise JobClosedError("This job is closed.")
    holder = page.locator("[data-page]").first
    shown = json.loads(holder.get_attribute("data-page") or "{}") if holder.count() else {}
    job, company = (shown.get("props", {}).get(name) or {} for name in ("job", "company"))
    scripts = page.locator("script[type='application/ld+json']").all_text_contents()
    data = next((found for script in scripts for found in _job_postings(script)), {})
    description = html_to_text(str(job.get("descriptionHtml") or data.get("description") or ""))
    if not description or not job.get("title"):
        return None
    years = str(job.get("minExperience") or "")
    if _YEARS.search(years) and not _YEARS.search(description):
        description += f"\n\nExperience: {years}"
    if pay := job.get("salaryRange"):
        description += f"\n\nPay: {pay}"
    location = re.sub(r"\bIN\b", "India", str(job.get("location") or ""))
    return JobPage(
        JobPosting(
            portal="ycombinator",
            url=link,
            title=html_to_text(str(job["title"])),
            company=str(company.get("name") or ""),
            location=location,
            work_mode=work_mode(location),
            job_type=as_text(types_named(job.get("type") or data.get("employmentType"))),
            posted_at=_published(data.get("datePosted")),
            is_priority=True,
        ),
        description,
    )


def _job_postings(script: str) -> Iterator[dict[str, Any]]:
    try:
        # Some sites put raw line breaks inside the text.
        waiting = [json.loads(script, strict=False)]
    except ValueError:
        return
    while waiting:
        item = waiting.pop(0)
        if isinstance(item, list):
            waiting += item
        elif isinstance(item, dict):
            if item.get("@type") in ("JobPosting", ["JobPosting"]):
                yield item
            waiting += [item["@graph"]] if "@graph" in item else []


def _years_needed(needs: object) -> str:
    months = needs.get("monthsOfExperience") if isinstance(needs, dict) else None
    if not isinstance(months, int | float) or months < 12:
        return ""
    return f"\n\nExperience: {months / 12:g}+ years"


def _pay(salary: object) -> str:
    """Such as "300000 to 600000 INR per year". Empty if the site gives no numbers."""
    value = salary.get("value") if isinstance(salary, dict) else None
    if not isinstance(salary, dict) or not isinstance(value, dict):
        return ""
    amounts = []
    for name in ("minValue", "maxValue", "value"):
        text = str(value.get(name) or "").replace(",", "")
        if re.fullmatch(r"\d+(?:\.\d+)?", text) and float(text) > 0:
            amounts.append(f"{float(text):.0f}")
    unit = str(value.get("unitText") or salary.get("unitText") or "year").lower()
    currency = salary.get("currency") or ""
    return f"{' to '.join(dict.fromkeys(amounts))} {currency} per {unit}" if amounts else ""


def _cities(places: object) -> list[str]:
    found = []
    for place in places if isinstance(places, list) else [places]:
        address = place.get("address") if isinstance(place, dict) else None
        city = address.get("addressLocality") if isinstance(address, dict) else address
        names = city if isinstance(city, list) else [city]
        found += [part.strip() for name in names if name for part in str(name).split("/")]
    return [name for name in dict.fromkeys(found) if name.lower() not in ("", "other", "others")]


def posted_time(shown: str, portal: str, now: datetime) -> datetime | None:
    """The latest time that fits a text such as "Reposted 3 days ago", or an exact time."""
    if re.match(r"\d{4}-\d\d-\d\dT", shown):
        return _published(shown)
    if re.search(r"\bjust now\b|\btoday\b|\bfew (?:minutes|hours) ago\b", shown, re.I):
        return now
    if day := re.search(r"\b([A-Z][a-z]{2} \d{1,2}, \d{4})\b", shown):
        with contextlib.suppress(ValueError):
            return _end_of(datetime.strptime(day[1], "%b %d, %Y").date(), now)
    age = re.search(r"(\d+)\+?\s*(minute|hour|day|week|month|year)s?\s+ago", shown, re.I)
    if age is None:
        return None
    unit = {"minute": 1, "hour": 60, "day": 1440, "week": 10080, "month": 43200, "year": 525600}
    posted = now - timedelta(minutes=int(age[1]) * unit[age[2].lower()])
    if portal in _COUNTS_CALENDAR_DAYS and unit[age[2].lower()] >= unit["day"]:
        return _end_of(posted.astimezone().date(), now)
    return posted


def _published(value: object) -> datetime | None:
    # Hirist writes the day first: 23-12-2026.
    text = re.sub(r"^(\d\d)-(\d\d)-(\d{4})$", r"\3-\2-\1", str(value))
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        return None
    if moment.tzinfo and moment.time() == clock.min:  # only the day is known
        return min(moment + timedelta(days=1, microseconds=-1), datetime.now(UTC))
    return moment if moment.tzinfo else _end_of(moment.date(), datetime.now(UTC))


def _end_of(day: date, now: datetime) -> datetime:
    """The last moment of a day, local time, but never in the future."""
    return min(datetime.combine(day, clock.max).astimezone(), now)


def main_text(page: Page) -> str:
    """The text of the page without menus, forms, notices and other jobs around it."""
    text = str(page.evaluate(_MAIN_TEXT))
    others = _OTHER_JOBS.search(text)
    # Such a heading can also stand above the description, as a link to what is below.
    before = text[: others.start()].rstrip() if others else ""
    return before if is_description(before) else text


def is_description(text: str) -> bool:
    about = {word.lower() for word in _ABOUT_WORK.findall(text)}
    return len(text) >= MIN_TEXT and len(about) >= 2


def _from_company(page: Page, link: str) -> JobPage | None:
    """A company's own page without job data, as from Oracle, Avature and PeopleStrong.

    Its title counts only if it is a heading too, since a list of jobs has another one.
    """
    text = main_text(page)
    named = [x.get_attribute("content") or "" for x in page.locator(_SHARED_TITLES).all()]
    headings = [heading.text_content() or "" for heading in page.locator(_HEADINGS).all()]
    shown = {normalise(heading) for heading in headings}
    title = next((x.strip() for x in named if normalise(x) and normalise(x) in shown), "")
    if not title or not is_description(text):
        return None
    site_names = page.locator("meta[property='og:site_name']").all()
    company = next((x.get_attribute("content") or "" for x in site_names), "")
    company = _CAREERS.sub("", company).strip() or _company_in_address(link)
    posting = JobPosting(
        portal=identify_site(link), url=link, title=title, company=company, is_priority=True
    )
    return JobPage(posting, text[:MAX_TEXT])


def _company_in_address(link: str) -> str:
    """ "Acme" for careers.acme.com and for acmecareers.jobsystem.com."""
    labels = [x for x in employer_host(link).split(".") if not _SITE_OF_CAREERS.fullmatch(x)]
    return re.sub(r"(?:careers?|jobs?)$", "", labels[0]).capitalize() if labels else ""


def _from_text(page_title: str, text: str, link: str) -> JobPage | None:
    """LinkedIn publishes no job data to people who are logged in."""
    lines = [line.strip() for line in text.splitlines()]
    start = next((n for n, line in enumerate(lines) if _START.match(line)), None)
    if start is None:
        return None
    end = next((n for n in range(start + 1, len(lines)) if _END.match(lines[n])), len(lines))
    description = "\n".join(line for line in lines[start + 1 : end] if line)
    description = re.sub(r"\s*…\s*(?:see )?more$", "", description)

    title = company = ""
    if identify_site(link) == "linkedin":
        # "(3) AI Engineer | Acme | LinkedIn", where (3) counts notifications.
        parts = re.sub(r"^\(\d+\+?\)\s*", "", page_title).split(" | ")
        if len(parts) >= 3:
            title, company = " | ".join(parts[:-2]), parts[-2]
    if not description or not title:
        return None
    # "Pune, Maharashtra, India · 2 weeks ago · Over 100 applicants"
    summary = next((line for line in lines[:start] if re.search(r"·.*\bago\b", line)), "")
    # LinkedIn shows "Full-time" or "Internship" as a line of its own.
    kinds = [kind for line in lines[:start] if len(line) < 20 for kind in types_named(line)]
    return JobPage(
        JobPosting(
            portal=identify_site(link),
            url=link,
            title=title,
            company=company,
            location=summary.split("·")[0],
            job_type=as_text(dict.fromkeys(kinds)),
            posted_at=posted_time(summary, identify_site(link), datetime.now(UTC)),
            is_priority=True,
        ),
        description,
    )
