"""Read search results. Each portal is one entry in SEARCH_PAGES. Nothing here clicks."""

import math
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from urllib.parse import quote, urlencode

from playwright.sync_api import Error, Page

from job_copilot.automation.job_page import posted_time
from job_copilot.core.filters import work_mode
from job_copilot.core.job_types import JobType, as_text, types_named
from job_copilot.core.jobs import JobPosting
from job_copilot.core.settings import Config, Profile
from job_copilot.core.text import normalise

RESULTS_WAIT_MS = 10_000
_NAUKRI_AGES = (1, 3, 7, 15, 30)
_INSTAHYRE_CITIES = {"bengaluru": "Bangalore", "gurugram": "Gurgaon"}
# As in "Pune (On-site)" and "Hybrid - Pune, Mumbai".
_MODE = re.compile(r"\s*\((?:remote|hybrid|on-?site)\)$|^(?:remote|hybrid)\s*-\s*", re.I)


@dataclass(frozen=True)
class SearchPage:
    address: Callable[[str, Config, Profile], str]
    card: str
    # JavaScript that turns one card into {url, title, company, location, posted}.
    read: str
    # How much longer than usual to wait between pages, if the site asks for it.
    pause_factor: int = 1
    # Visitors can search too. That needs no login and spares the user's account.
    is_public: bool = False
    # The cards show no dates, but a newer job always has a higher number.
    dated_by_number: bool = False
    # One page lists the new jobs of every title, so one visit is enough.
    has_every_title: bool = False
    # A second page for the same title, where the site keeps some kinds of jobs apart.
    more: Callable[[str, Config, Profile], str | None] | None = None


# LinkedIn and Indeed can be asked for some kinds of jobs. LinkedIn has no word for freelance.
_LINKEDIN_TYPES = {
    JobType.FULL_TIME: "F",
    JobType.INTERNSHIP: "I",
    JobType.CONTRACT: "C",
    JobType.PART_TIME: "P",
    JobType.TEMPORARY: "T",
    JobType.FREELANCE: "C",
}
# Indeed would leave out jobs that state no kind. Those are full-time, so it is not asked for that.
_INDEED_TYPES = {
    JobType.INTERNSHIP: "internship",
    JobType.CONTRACT: "contract",
    JobType.PART_TIME: "parttime",
    JobType.TEMPORARY: "temporary",
}


def _with_kind(title: str, config: Config) -> str:
    """What to search for on a site that has no filter for internships."""
    return f"{title} Intern" if config.job_types == [JobType.INTERNSHIP] else title


def _linkedin_address(title: str, config: Config, _: Profile) -> str:
    query = {"keywords": title, "location": "India", "sortBy": "DD"}
    if config.posted_within_hours is not None:
        query["f_TPR"] = f"r{config.posted_within_hours * 3600}"
    if config.job_types:
        query["f_JT"] = ",".join(dict.fromkeys(_LINKEDIN_TYPES[t] for t in config.job_types))
    return f"https://www.linkedin.com/jobs/search/?{urlencode(query, quote_via=quote)}"


def _naukri_address(title: str, config: Config, profile: Profile) -> str:
    title = _with_kind(title, config)
    # Naukri ignores every filter unless the path matches the title.
    path = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
    query = {"k": title.lower()}
    if profile.years_experience is not None:
        query["experience"] = str(int(profile.years_experience))
    limit = config.posted_within_hours
    if limit is not None and (age := next((a for a in _NAUKRI_AGES if a * 24 >= limit), None)):
        query["jobAge"] = str(age)
    return f"https://www.naukri.com/{path}-jobs?{urlencode(query, quote_via=quote)}"


def _hirist_address(title: str, config: Config, profile: Profile) -> str:
    words = re.sub(r"[^a-z0-9]+", "-", _with_kind(title, config).lower()).strip("-")
    query = {"query": words}
    if profile.years_experience is not None:
        # Jobs that ask for at most this many years.
        query |= {"minexp": "0", "maxexp": str(int(profile.years_experience))}
    limit = config.posted_within_hours
    if limit is not None and limit <= 72:
        query["posting"] = "3"  # days, the shortest choice
    return f"https://www.hirist.com/search/{words}?{urlencode(query)}&page=0"


def _instahyre_address(title: str, config: Config, profile: Profile) -> str:
    query = {"company_size": "0", "isLandingPage": "true", "job_type": "0", "offset": "0"}
    query |= {"search": "true", "skills": title}
    if profile.years_experience is not None:
        query["years"] = str(int(profile.years_experience))
    cities = [_INSTAHYRE_CITIES.get(c.lower(), c) for c in config.preferred_locations]
    if cities:
        if "Remote" in config.work_modes:
            cities.append("Work From Home")
        query["location"] = ",".join(dict.fromkeys(cities))
    return f"https://www.instahyre.com/search-jobs?{urlencode(query, quote_via=quote)}"


def _indeed_address(title: str, config: Config, _: Profile) -> str:
    query = {"q": title, "l": "India"}
    if config.posted_within_hours is not None:
        query["fromage"] = str(math.ceil(config.posted_within_hours / 24))
    # It takes one kind only. With more of them the cards tell which to keep.
    if len(config.job_types) == 1 and (kind := _INDEED_TYPES.get(config.job_types[0])):
        query["jt"] = kind
    # Only the first page: its robots.txt rules out the others.
    return f"https://in.indeed.com/jobs?{urlencode(query | {'sort': 'date'})}"


# Unstop cannot sort a text search by date. Its lists per role show new jobs first, after a few
# promoted ones. The first role with a word of the title is used.
_UNSTOP_ROLES = (
    (
        r"ai|ml|aiml|genai|llm|nlp|machine learning|artificial intelligence",
        "machine-learning-engineering",
    ),
    (r"data scien\w+", "data-science"),
    (r"data analy\w+", "data-analysis"),
    (r"full ?stack|me[ar]n", "full-stack-development"),
    (r"front ?end|react|angular", "frontend-development"),
    (r"back ?end|python|java|node", "backend-development"),
    (r"software|sde|developer", "software-development"),
)


def _unstop_address(title: str, config: Config, _profile: Profile) -> str:
    # Internships have a list of their own.
    kind = "internship" if config.job_types == [JobType.INTERNSHIP] else "job"
    return _unstop_list(title, kind)


def _unstop_internships(title: str, config: Config, _profile: Profile) -> str | None:
    is_wanted = JobType.INTERNSHIP in config.job_types and len(config.job_types) > 1
    return _unstop_list(title, "internship") if is_wanted else None


def _unstop_list(title: str, kind: str) -> str:
    words = normalise(title)
    role = next((r for terms, r in _UNSTOP_ROLES if re.search(rf"\b(?:{terms})\b", words)), None)
    query = {"roles": role} if role else {"searchTerm": title}
    return f"https://unstop.com/{kind}?{urlencode(query | {'oppstatus': 'open'})}"


def _ycombinator_address(_title: str, _config: Config, _profile: Profile) -> str:
    # Its lists per role are the same as this one, which has all jobs in India.
    return "https://www.ycombinator.com/jobs/location/india"


def _cutshort_address(_title: str, _config: Config, _profile: Profile) -> str:
    # Its robots.txt rules out the text search. This page lists all jobs, newest first.
    return "https://cutshort.io/jobs/startup-jobs"


SEARCH_PAGES = {
    "linkedin": SearchPage(
        _linkedin_address,
        # Its class names change often. The cards have no links, only the job's number.
        "[role=button][componentkey^='job-card-component-ref-']",
        """card => {
          const lines = [...card.querySelectorAll('p')].map(p =>
            (p.querySelector('[aria-hidden=true]') ?? p).textContent);
          return {
            url: 'https://www.linkedin.com/jobs/view/'
              + card.getAttribute('componentkey').split('-').pop() + '/',
            title: lines[0], company: lines[1], location: lines[2],
            posted: lines.slice(3).find(line => / ago$|just now/i.test(line.trim())),
          };
        }""",
    ),
    "naukri": SearchPage(
        _naukri_address,
        ".srp-jobtuple-wrapper",
        """card => {
          const text = name => card.querySelector(name)?.textContent;
          return {
            url: card.querySelector('a.title')?.href,
            title: text('a.title'), company: text('.comp-name'), location: text('.locWdth'),
            posted: text('.job-post-day'),
          };
        }""",
    ),
    "hirist": SearchPage(
        _hirist_address,
        ".joblist-card-v2",
        # No company is shown. The title holds a save icon after its text.
        """card => {
          const part = name => card.querySelector(`[data-testid=${name}]`);
          const link = card.querySelector("a[href*='/j/']");
          const places = part('job_location')?.textContent.split('/') ?? [];
          return {
            url: link && link.origin + link.pathname,
            title: part('job_title')?.firstChild?.textContent,
            location: places.filter(place => !/^others?$/i.test(place.trim())).join(', '),
            posted: part('date_posted')?.textContent,
          };
        }""",
        pause_factor=2,  # its robots.txt asks for 10 seconds
        is_public=True,
    ),
    "instahyre": SearchPage(
        _instahyre_address,
        "a#employer-profile-opportunity[href*='/job-']",
        # The card says "Company - Title", and either can contain " - ". The address has the title.
        """card => {
          const shown = card.querySelector('.company-name')?.textContent.trim() ?? '';
          const plain = text => text.toLowerCase().replace(/[^a-z0-9]/g, '');
          const inLink = card.pathname.replace(/^\\/job-\\d+-/, '').split('-at-')[0];
          const parts = shown.split(' - ');
          const matches = n => plain(parts.slice(n).join('')) === plain(inLink);
          let first = parts.findIndex((_, n) => n > 0 && matches(n));
          if (first < 0) first = parts.length > 1 ? 1 : 0;
          return {
            url: card.origin + card.pathname,
            title: parts.slice(first).join(' - '), company: parts.slice(0, first).join(' - '),
            location: card.querySelector('.chip-location')?.textContent,
          };
        }""",
        is_public=True,
        dated_by_number=True,
    ),
    "indeed": SearchPage(
        _indeed_address,
        "a[data-jk]",
        # The cards show only the day. The data in the page has the exact time.
        """card => {
          const model = window.mosaic?.providerData?.['mosaic-provider-jobcards']?.metaData;
          const job = model?.mosaicProviderJobCardsModel?.results
            ?.find(job => job.jobkey === card.dataset.jk);
          if (!job) return {};
          const modes = { REMOTE_ALWAYS: 'Remote', REMOTE_HYBRID: 'Hybrid' };
          const mode = modes[job.remoteWorkModel?.type];
          const place = job.formattedLocation;
          return {
            url: `${card.origin}/viewjob?jk=${job.jobkey}`,
            title: job.title, company: job.company,
            location: [mode, place !== 'Remote' && place].filter(Boolean).join(' - '),
            posted: job.createDate && new Date(job.createDate).toISOString(),
            kind: job.jobTypes,
          };
        }""",
        pause_factor=4,  # it checks for robots when pages follow each other quickly
        is_public=True,
    ),
    "unstop": SearchPage(
        _unstop_address,
        "a.item:is([href*='/jobs/'], [href*='/internships/'])",
        """card => {
          const text = name => card.querySelector(name)?.textContent.trim();
          const modes = { 'in office': 'On-site', hybrid: 'Hybrid', 'work from home': 'Remote' };
          const [first, ...rest] = (text('.job_location') ?? '').split('|').map(s => s.trim());
          const mode = modes[first.toLowerCase()];
          const place = (mode ? rest : [first, ...rest]).join(', ');
          return {
            url: card.origin + card.pathname, title: text('h3'), company: text('p'),
            location: place && mode ? `${place} (${mode})` : place || mode,
            posted: [...card.querySelectorAll('label')].map(label => label.textContent.trim())
              .find(label => label.startsWith('Posted')),
            kind: card.pathname.startsWith('/internships/') ? 'Internship'
              : /\\b(?:full|part) time\\b/i.exec(card.textContent)?.[0],
            minYears: Number(
              /(\\d+)\\s*(?:-\\s*\\d+\\s*)?years?/.exec(card.textContent)?.[1]
            ) || null,
          };
        }""",
        is_public=True,
        more=_unstop_internships,
    ),
    "ycombinator": SearchPage(
        _ycombinator_address,
        "a[href*='/companies/'][href*='/jobs/']",
        """card => {
          const page = JSON.parse(document.querySelector('[data-page]')?.dataset.page ?? '{}');
          const job = page.props?.jobPostings?.find(job => job.url === card.pathname);
          if (!job) return {};
          return {
            url: card.origin + job.url, title: job.title, company: job.companyName,
            location: job.location?.replace(/\\bIN\\b/g, 'India'),
            posted: job.createdAt && job.createdAt + ' ago', kind: job.type,
            minYears: parseInt(job.minExperience) || null,
          };
        }""",
        is_public=True,
        has_every_title=True,
    ),
    "cutshort": SearchPage(
        _cutshort_address,
        "h2 a[href*='/job/']",
        # The cards show only the day. The data in the page has the exact time.
        """card => {
          const data = JSON.parse(document.getElementById('__NEXT_DATA__')?.textContent ?? '{}');
          const lists = data.props?.pageProps?.dehydratedState?.queries ?? [];
          const job = lists.flatMap(list => list.state?.data?.data?.pageData?.jobs ?? [])
            .find(job => new URL(job.publicUrl).pathname === card.pathname);
          if (!job) return {};
          const isRemote = ['remote_only', 'remote_okay'].includes(job.remoteType);
          const cities = (job.locations ?? []).join(', ');
          return {
            url: job.publicUrl, title: job.headline, company: job.companyId?.name,
            location: [isRemote && 'Remote', cities].filter(Boolean).join(' - '),
            posted: job.jobFactSummary?.postedDate, minYears: job.expRange?.min,
          };
        }""",
        is_public=True,
        has_every_title=True,
    ),
}


def read_results(page: Page, portal: str, now: datetime) -> list[JobPosting]:
    """The jobs on a page of search results. Empty if there are none, or the page has changed."""
    search = SEARCH_PAGES[portal]
    cards = page.locator(search.card)
    try:
        cards.first.wait_for(timeout=RESULTS_WAIT_MS)
    except Error:
        return []
    found = cards.evaluate_all(f"cards => cards.map({search.read})")
    return [_posting(portal, card, now) for card in found if card.get("url") and card["title"]]


def _posting(portal: str, card: dict[str, Any], now: datetime) -> JobPosting:
    shown = " ".join((card.get("location") or "").split())
    place = _MODE.sub("", shown)
    return JobPosting(
        portal=portal,
        url=str(card["url"]),
        title=" ".join(str(card["title"]).split()),
        company=card.get("company") or "",
        location=place,
        work_mode=work_mode(shown),
        posted_at=posted_time(card.get("posted") or "", portal, now),
        min_years=card.get("minYears"),
        job_type=as_text(types_named(card.get("kind"))) or None,
    )
