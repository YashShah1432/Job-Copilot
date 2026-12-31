"""Openings on the career pages of companies the user watches.

Greenhouse, Lever, Ashby and SmartRecruiters publish them for everyone, so this needs no browser
and no login.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from urllib.parse import parse_qs, quote, unquote, urlsplit

import httpx2

from job_copilot.core.job_types import as_text, types_named
from job_copilot.core.job_url import identify_site
from job_copilot.core.jobs import JobPosting
from job_copilot.core.places import CITY_ALIASES
from job_copilot.core.text import contains_phrase, html_to_text, normalise

TIMEOUT_SECONDS = 20
MAX_PAGES = 5  # of 100 jobs, on SmartRecruiters
# Checked on 2026-12-28: they publish their openings and had jobs in India.
SUGGESTIONS = (
    "https://job-boards.greenhouse.io/groww",
    "https://job-boards.greenhouse.io/razorpaysoftwareprivatelimited",
    "https://job-boards.greenhouse.io/hackerrank",
    "https://job-boards.greenhouse.io/inmobi",
    "https://job-boards.greenhouse.io/mongodb",
    "https://job-boards.greenhouse.io/okta",
    "https://job-boards.greenhouse.io/zscaler",
    "https://job-boards.greenhouse.io/purestorage",
    "https://job-boards.greenhouse.io/rubrik",
    "https://job-boards.greenhouse.io/turing",
    "https://jobs.lever.co/meesho",
    "https://jobs.lever.co/cred",
    "https://jobs.lever.co/paytm",
    "https://jobs.lever.co/fampay",
    "https://jobs.lever.co/hevodata",
    "https://jobs.lever.co/zeta",
    "https://jobs.lever.co/mindtickle",
    "https://jobs.lever.co/gohighlevel",
    "https://jobs.ashbyhq.com/sarvam",
    "https://jobs.ashbyhq.com/bolna",
    "https://jobs.ashbyhq.com/smallest",
    "https://jobs.ashbyhq.com/ema",
    "https://jobs.ashbyhq.com/signoz",
    "https://jobs.ashbyhq.com/atlan",
    "https://careers.smartrecruiters.com/Freshworks",
    "https://careers.smartrecruiters.com/Swiggy",
)

_LINKS = {
    "greenhouse": "https://job-boards.greenhouse.io/{}",
    "lever": "https://jobs.lever.co/{}",
    "ashby": "https://jobs.ashbyhq.com/{}",
    "smartrecruiters": "https://careers.smartrecruiters.com/{}",
}
_LISTS = {
    "greenhouse": "https://boards-api.greenhouse.io/v1/boards/{}/jobs",
    "lever": "https://api.lever.co/v0/postings/{}?mode=json",
    "ashby": "https://api.ashbyhq.com/posting-api/job-board/{}",
    "smartrecruiters": "https://api.smartrecruiters.com/v1/companies/{}/postings",
}
_EUROPE = "https://api.eu.lever.co/v0/postings/{}?mode=json"
# On the page itself some companies send the visitor to their own site. This form always opens.
_GREENHOUSE_FORM = "https://boards.greenhouse.io/embed/job_app?for={}&token={}"
_SMARTRECRUITERS_JOB = "https://jobs.smartrecruiters.com/{}/{}"

_MODE_WORDS = frozenset(
    """
    and at based from full fully home hybrid in job location locations mode multiple office on
    only onsite optional or remote site time travel various wfh work working
    """.split()  # noqa: SIM905 - easier to read and extend
)
_OPEN_REGIONS = (
    "india",
    "anywhere",
    "worldwide",
    "global",
    "globally",
    "apac",
    "asia",
)


class BoardError(Exception):
    """The openings cannot be read. The message is safe to show."""


@dataclass(frozen=True)
class Board:
    site: str
    name: str
    in_europe: bool = False  # Lever keeps European customers on their own servers

    @property
    def link(self) -> str:
        link = _LINKS[self.site].format(quote(self.name))
        return link.replace("jobs.lever.co", "jobs.eu.lever.co") if self.in_europe else link

    @property
    def job_links_start(self) -> str:
        """What the links of all its openings have in common."""
        if self.site == "greenhouse":
            return _GREENHOUSE_FORM.format(self.name, "")
        if self.site == "smartrecruiters":
            return _SMARTRECRUITERS_JOB.format(quote(self.name), "")
        return f"{self.link}/"


@dataclass
class Opening:
    posting: JobPosting
    published_at: datetime | None
    # Empty if the list does not have it. `read_description` gets it then.
    description: str = ""


@dataclass(frozen=True)
class FoundBoard:
    link: str
    company: str
    open: int
    in_india: int


def board_from_link(link: str) -> Board | None:
    """The list of openings that a link belongs to, or None if it is on no known site."""
    try:
        site = identify_site(link)
    except ValueError:
        return None
    if site not in _LISTS:
        return None
    parts = urlsplit(link.strip())
    first = unquote(parts.path.strip("/").split("/")[0])
    if site == "greenhouse":
        first = parse_qs(parts.query).get("for", [first])[0]
    if not re.fullmatch(r"[\w .&-]+", first) or first in ("embed", "oneclick-ui"):
        return None
    return Board(site, first, ".eu.lever.co" in parts.netloc)


def find_boards(typed: str, http: httpx2.Client) -> list[FoundBoard]:
    """The lists of openings for a link or a company's name."""
    board = board_from_link(typed)
    if board is None and re.match(r"\s*https?://", typed):
        raise BoardError(
            "That page is not on Greenhouse, Lever, Ashby or SmartRecruiters. "
            "Try only the name of the company."
        )
    if board is None and re.search(r"\w", typed):
        words = normalise(typed).split()
        names = dict.fromkeys(("".join(words), "-".join(words)))
        candidates = [Board(site, name) for site in _LISTS for name in names]
    else:
        candidates = [board] if board else []
    found = []
    for candidate in candidates:
        try:
            openings = read_board(candidate, http)
        except BoardError:
            continue
        if openings:
            near = sum(is_open_to_india(o.posting.location) for o in openings)
            company = openings[0].posting.company
            found.append(FoundBoard(candidate.link, company, len(openings), near))
    if not found:
        raise BoardError(
            "No openings were found. The company may use another system, or another name there. "
            "Open one of its jobs and paste the link."
        )
    return found


def is_complete(board: Board, openings: list[Opening]) -> bool:
    """Whether these are all openings, and not only the first pages of them."""
    return board.site != "smartrecruiters" or len(openings) < MAX_PAGES * 100


def read_board(board: Board, http: httpx2.Client) -> list[Opening]:
    if board.site == "smartrecruiters":
        return _read_smartrecruiters(board, http)
    address = _EUROPE if board.in_europe else _LISTS[board.site]
    data = _get(http, address.format(quote(board.name)))
    jobs = data if isinstance(data, list) else data.get("jobs", [])
    read = _READERS[board.site]
    return [read(board, job) for job in jobs if isinstance(job, dict)]


def read_description(board: Board, opening: Opening, http: httpx2.Client) -> str:
    """The full text of a job, where the list leaves it out."""
    if opening.description or not opening.posting.external_id:
        return opening.description
    address = f"{_LISTS[board.site].format(quote(board.name))}/{opening.posting.external_id}"
    data = _get(http, address)
    if not isinstance(data, dict):
        return ""
    if board.site == "greenhouse":
        return html_to_text(str(data.get("content") or ""))
    return smartrecruiters_text(data)


def smartrecruiters_text(job: dict[str, Any]) -> str:
    """The description of one job, as SmartRecruiters publishes it."""
    sections = (job.get("jobAd") or {}).get("sections") or {}
    parts = [
        f"{section.get('title') or ''}\n{html_to_text(str(section.get('text') or ''))}"
        for section in sections.values()
        if isinstance(section, dict) and section.get("text")
    ]
    return "\n\n".join(part.strip() for part in parts)


def smartrecruiters_mode(place: dict[str, Any]) -> str | None:
    return "Remote" if place.get("remote") else "Hybrid" if place.get("hybrid") else None


def is_open_to_india(location: str) -> bool:
    """Whether somebody in India can take the job, as far as its place tells.

    These lists cover the whole world, and "Remote" alone often means one country.
    """
    text = normalise(location)
    if any(contains_phrase(text, region) for region in _OPEN_REGIONS):
        return True
    words = [word for word in text.split() if word not in _MODE_WORDS]
    return not words or is_in_india(location)


def is_in_india(place: str) -> bool:
    text = normalise(place)
    return any(contains_phrase(text, name) for name in ("india", *_INDIAN_CITIES))


_INDIAN_CITIES = frozenset(
    """
    ahmedabad bengaluru bhopal bhubaneswar chandigarh chennai coimbatore dehradun delhi faridabad
    ghaziabad goa gurugram hyderabad indore jaipur kochi kolkata lucknow mohali mumbai mysuru nagpur
    nashik noida pune surat thane trivandrum vadodara visakhapatnam
    """.split()  # noqa: SIM905 - easier to read and extend
) | {name for names in CITY_ALIASES.items() for name in names}


def _get(http: httpx2.Client, address: str, params: dict[str, str] | None = None) -> Any:
    try:
        answer = http.get(address, params=params, timeout=TIMEOUT_SECONDS, follow_redirects=True)
        if answer.status_code == 200:
            return answer.json()
    except (httpx2.HTTPError, ValueError) as error:
        raise BoardError("The openings could not be loaded. Try again later.") from error
    if answer.status_code == 404:
        raise BoardError("This company has no list of openings there any more.")
    raise BoardError(f"The site did not give the openings (error {answer.status_code}).")


def _greenhouse(board: Board, job: dict[str, Any]) -> Opening:
    number = str(job.get("id") or "")
    name = str(job.get("company_name") or board.name).strip()
    company = re.sub(r"\s+(?:Careers?|Job Board|Jobs)$", "", name)
    return _opening(
        board,
        url=_GREENHOUSE_FORM.format(board.name, number),
        number=number,
        company=company,
        title=job.get("title"),
        location=(job.get("location") or {}).get("name"),
        published=job.get("first_published") or job.get("updated_at"),
    )


def _lever(board: Board, job: dict[str, Any]) -> Opening:
    groups = job.get("categories") or {}
    places = groups.get("allLocations") or [groups.get("location")]
    lists = [f"{item.get('text')}\n{item.get('content')}" for item in job.get("lists") or []]
    text = [str(job.get("description") or ""), *lists, str(job.get("additional") or "")]
    created = job.get("createdAt")
    return _opening(
        board,
        url=str(job.get("hostedUrl") or ""),
        number=str(job.get("id") or ""),
        company=_readable(board.name),
        title=job.get("text"),
        location=_places(places, job.get("country")),
        mode=job.get("workplaceType"),
        kind=groups.get("commitment"),
        published=datetime.fromtimestamp(created / 1000, UTC).isoformat() if created else None,
        description="\n\n".join(filter(None, map(html_to_text, text))),
    )


def _ashby(board: Board, job: dict[str, Any]) -> Opening:
    places = [job.get("location")]
    places += [other.get("location") for other in job.get("secondaryLocations") or []]
    return _opening(
        board,
        url=str(job.get("jobUrl") or ""),
        number=str(job.get("id") or ""),
        company=_readable(board.name),
        title=job.get("title"),
        location=_places(places),
        mode=job.get("workplaceType") or ("Remote" if job.get("isRemote") else None),
        kind=job.get("employmentType"),
        published=job.get("publishedAt"),
        description=html_to_text(str(job.get("descriptionHtml") or "")),
    )


_READERS: dict[str, Callable[[Board, dict[str, Any]], Opening]] = {
    "greenhouse": _greenhouse,
    "lever": _lever,
    "ashby": _ashby,
}


def _read_smartrecruiters(board: Board, http: httpx2.Client) -> list[Opening]:
    """Only jobs in India, as some companies have thousands."""
    found: list[Opening] = []
    for page in range(MAX_PAGES):
        query = {"country": "in", "limit": "100", "offset": str(page * 100)}
        data = _get(http, _LISTS[board.site].format(quote(board.name)), query)
        jobs = data.get("content") or [] if isinstance(data, dict) else []
        for job in jobs:
            place = job.get("location") or {}
            number = str(job.get("id") or "")
            company = (job.get("company") or {}).get("name") or board.name
            found.append(
                _opening(
                    board,
                    url=_SMARTRECRUITERS_JOB.format(quote(board.name), number),
                    number=number,
                    company=company,
                    title=job.get("name"),
                    location=", ".join(filter(None, [place.get("city"), "India"])),
                    mode=smartrecruiters_mode(place),
                    kind=(job.get("typeOfEmployment") or {}).get("label"),
                    published=job.get("releasedDate"),
                )
            )
        if len(jobs) < 100:
            break
    return found


def _opening(
    board: Board,
    *,
    url: str,
    number: str,
    company: str,
    title: object,
    location: object,
    published: object,
    mode: str | None = None,
    kind: object = None,
    description: str = "",
) -> Opening:
    modes = {"remote": "Remote", "hybrid": "Hybrid", "onsite": "Onsite", "on site": "Onsite"}
    posting = JobPosting(
        portal=board.site,
        url=url or board.link,
        external_id=number or None,
        company=company,
        title=str(title or ""),
        location=str(location or ""),
        work_mode=modes.get(normalise(mode or "")),
        job_type=as_text(types_named(kind)),
    )
    return Opening(posting, _moment(published), description)


def _places(places: list[Any], country: object = None) -> str:
    names = [str(place).strip() for place in places if place and str(place).lower() != "multiple"]
    if country == "IN" and not any("india" in name.lower() for name in names):
        names.append("India")
    return "; ".join(dict.fromkeys(names))


def _readable(name: str) -> str:
    """These sites only give the name in the address, such as "hevodata"."""
    return name if re.search(r"[A-Z ]", name) else name.replace("-", " ").title()


def _moment(text: object) -> datetime | None:
    try:
        moment = datetime.fromisoformat(str(text))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)
