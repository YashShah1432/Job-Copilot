"""`--search`: collect new jobs from the portals. Opens search pages only, slowly."""

import sys
import time
from collections import Counter
from contextlib import closing
from datetime import UTC, datetime, timedelta

import httpx2
from playwright.sync_api import BrowserContext, Error

from job_copilot.automation.assistant import RunState, open_page
from job_copilot.automation.browser import BrowserError, current_page, open_browser
from job_copilot.automation.job_page import JobPageError, read_job, stays_logged_out
from job_copilot.automation.job_search import SEARCH_PAGES, read_results
from job_copilot.browser_commands import (
    ask_about_check,
    browser_problem,
    let_user_log_in,
    logs_in_by_itself,
    tell_login_needed,
)
from job_copilot.console import console, say
from job_copilot.core.company_boards import (
    BoardError,
    Opening,
    board_from_link,
    is_complete,
    is_open_to_india,
    read_board,
    read_description,
)
from job_copilot.core.database import DATABASE_NAME, open_database
from job_copilot.core.filters import (
    Listing,
    Reason,
    check_listing,
    check_search_result,
    is_other_type,
    title_words,
)
from job_copilot.core.job_types import as_text
from job_copilot.core.job_url import PORTAL_DOMAINS, SET_ASIDE, external_id_from_url
from job_copilot.core.jobs import JobPosting, JobStore
from job_copilot.core.match_score import best_first
from job_copilot.core.paths import get_user_data_dir
from job_copilot.core.settings import Config, Profile, filter_hash, load_settings
from job_copilot.core.vault import SessionVault, VaultError
from job_copilot.sign_in_commands import is_login_saved

ALL = "all"
COMPANIES = "companies"  # the career pages the user watches
PAUSE_MS = 5000  # between two pages, to be gentle with the site and the account
BOARD_PAUSE_SECONDS = 1.0  # these are made for programs
MAX_SHOWN = 30
EVERY_TITLE = "All your job titles"


def find_jobs(site: str) -> int:
    data_dir = get_user_data_dir()
    if not (data_dir / DATABASE_NAME).exists():
        say("No database yet. Run: job-copilot --init")
        return 1
    offered = [portal for portal in SEARCH_PAGES if portal not in SET_ASIDE]
    if site not in (ALL, COMPANIES, *SEARCH_PAGES):
        say(f"Search works on: {', '.join([*offered, COMPANIES])}. Other portals will follow.")
        return 1
    problems = 0
    try:
        config = load_settings(data_dir / "config.json", Config)
        profile = load_settings(data_dir / "profile.json", Profile)
        titles = distinct_titles(config.job_titles)
        if not titles:
            say(f"Add job_titles to {data_dir / 'config.json'} first.")
            return 1
        portals = [p for p in offered if p in config.enabled_portals] if site == ALL else [site]
        if site == COMPANIES:
            portals = []
            if not config.watched_companies:
                say("Add companies to watch in the settings first.")
                return 1
        vault = SessionVault(data_dir)
        with closing(open_database(data_dir / DATABASE_NAME)) as conn:
            store = JobStore(conn, config.repost_window_days)
            if site in (ALL, COMPANIES) and config.watched_companies:
                problems += _search_companies(store, config, profile)
            for portal in portals:
                try:
                    is_public = SEARCH_PAGES[portal].is_public
                    login = None if is_public else vault.load(portal)
                    is_missing = login is None and not is_public
                    log_in_first = (
                        f"\nNot logged in to {portal}. Log in, or turn it off in the settings."
                        f"\nRun: job-copilot --login {portal}"
                    )
                    if is_missing and not is_login_saved():
                        tell_login_needed(portal)
                        raise BrowserError(log_in_first)
                    with open_browser(login) as context:
                        if is_missing and not let_user_log_in(context, portal, may_ask=False):
                            tell_login_needed(portal)
                            raise BrowserError(log_in_first)
                        limits = config.for_sites([portal])
                        if not _search(context, portal, titles, store, limits, profile):
                            problems += 1
                        elif not is_public:
                            # Sites renew their login cookies, so keep the newest ones.
                            vault.save(portal, dict(context.storage_state()))
                except (BrowserError, Error, VaultError) as error:
                    say(browser_problem(error) if isinstance(error, Error) else error)
                    problems += 1
            show_waiting(store, config, profile)
    except (OSError, ValueError) as error:
        say(error)
        return 1
    return 1 if problems else 0


def _search(
    context: BrowserContext,
    portal: str,
    titles: list[str],
    store: JobStore,
    config: Config,
    profile: Profile,
) -> bool:
    """Search for some of the titles. Returns whether the site cooperated."""
    now = datetime.now(UTC)
    search = SEARCH_PAGES[portal]
    pause = PAUSE_MS * search.pause_factor
    known: dict[int, datetime] = {}
    seen: set[str] = set()
    visited: set[str] = set()
    skipped: Counter[str] = Counter()
    new = 0
    say(f"\nSearching {portal}")
    if config.job_types:
        say(f"  only {as_text(config.job_types)}")
    chosen = store.titles_to_search(portal, titles, config.max_searches_per_run)
    if search.has_every_title:
        chosen = [EVERY_TITLE]
    pages = [(title, search.address(title, config, profile)) for title in chosen]
    if search.more:
        more = [(title, search.more(title, config, profile)) for title in chosen]
        pages += [(title, address) for title, address in more if address]
    for title, address in pages:
        if address in visited:  # on some sites similar titles share a page
            store.mark_searched(portal, title)
            continue
        if visited:
            current_page(context).wait_for_timeout(pause)
        visited.add(address)
        problem = open_page(context, address)
        if problem is RunState.PAUSED_BLOCKED and ask_about_check(context) != "continue":
            say("  The site is limiting visits or checking for robots. Try again much later.")
            return False
        is_out = _is_logged_out(context, problem, address, is_public=search.is_public)
        if is_out and not search.is_public and logs_in_by_itself(context, address):
            problem = open_page(context, address)
            is_out = _is_logged_out(context, problem, address, is_public=search.is_public)
        if is_out:
            say(f"  You are not logged in. Run: job-copilot --login {portal}")
            tell_login_needed(portal)
            return False
        results = read_results(current_page(context), portal, now)
        store.mark_searched(portal, title)
        say(f"  {title}: {len(results) or 'no'} results")
        if search.has_every_title:
            _tell_if_outdated(results, config, now)
        suitable = []
        for posting in results:
            if posting.url in seen:
                continue
            seen.add(posting.url)
            if reason := _check(posting, config, profile, now):
                skipped[reason] += 1
            else:
                suitable.append(posting)
        if search.dated_by_number and config.posted_within_hours is not None:
            if not _find_dates(context, suitable, known, config, now, pause):
                say("  The site is limiting visits or checking for robots. Try again much later.")
                return False
            for posting in suitable:
                posting.posted_at = _latest_date(posting, known, now)
        for posting in suitable:
            if reason := _check(posting, config, profile, now):
                skipped[reason] += 1
            else:
                new += store.record(posting).is_new
    say(f"  {len(seen)} jobs seen, {new} new and suitable at first sight")
    if skipped:
        say("  skipped: " + ", ".join(f"{total} {why}" for why, total in skipped.most_common()))
    return True


def _is_logged_out(
    context: BrowserContext, problem: RunState | None, address: str, *, is_public: bool
) -> bool:
    return problem is RunState.PAUSED_LOGIN or (
        not is_public and stays_logged_out(current_page(context), address)
    )


def _search_companies(store: JobStore, config: Config, profile: Profile) -> int:
    """Read the lists of openings of the watched companies. Returns how many could not be read."""
    now = datetime.now(UTC)
    problems = 0
    skipped: Counter[str] = Counter()
    say("\nLooking at the companies you watch")
    with httpx2.Client() as http:
        for number, link in enumerate(config.watched_companies):
            console().check()
            if number:
                time.sleep(BOARD_PAUSE_SECONDS)
            board = board_from_link(link)
            if board is None:
                continue
            try:
                openings = read_board(board, http)
                new = 0
                for opening in openings:
                    if reason := _check_opening(opening, config, profile, now):
                        skipped[reason] += 1
                        continue
                    is_known = store.find(opening.posting.url) is not None
                    text = "" if is_known else read_description(board, opening, http)
                    if reason := check_listing(_listing(opening.posting), text, config, now).reason:
                        skipped[reason] += 1
                        continue
                    result = store.record(opening.posting)
                    if text:
                        store.keep_description(result.job_id, text)
                    new += result.is_new
            except BoardError as error:
                say(f"  {board.name}: {error}")
                problems += 1
                continue
            closed = 0
            if is_complete(board, openings):
                links = [opening.posting.url for opening in openings]
                closed = store.close_missing(board.site, board.job_links_start, links)
            name = openings[0].posting.company if openings else board.name
            say(
                f"  {name}: {len(openings) or 'no'} open, {new} new and suitable at first sight"
                + (f", {closed} closed since" if closed else "")
            )
    if skipped:
        say("  skipped: " + ", ".join(f"{total} {why}" for why, total in skipped.most_common()))
    return problems


def _check_opening(opening: Opening, config: Config, profile: Profile, now: datetime) -> str | None:
    limit = config.watched_within_days
    published = opening.published_at
    if limit is not None and published and now - published > timedelta(days=limit):
        return Reason.TOO_OLD
    if not is_open_to_india(opening.posting.location):
        return Reason.LOCATION_MISMATCH
    return _check(opening.posting, config, profile, now)


def _tell_if_outdated(results: list[JobPosting], config: Config, now: datetime) -> None:
    """A site can show visitors a copy of its list from the day before."""
    limit = config.posted_within_hours
    newest = max((job.posted_at for job in results if job.posted_at), default=None)
    if newest and limit is not None and now - newest >= timedelta(hours=limit):
        say(f"  This list is old: the newest job in it is from {newest.astimezone():%d %b, %H:%M}.")
        say("  Newer jobs will show up once the site lists them.")


def _check(posting: JobPosting, config: Config, profile: Profile, now: datetime) -> str | None:
    listing = _listing(posting)
    return check_search_result(listing, config, profile, now, posting.min_years).reason


def _listing(posting: JobPosting) -> Listing:
    return Listing(
        posting.company,
        posting.title,
        posting.location,
        posting.work_mode,
        posting.posted_at,
        posting.job_type,
    )


def _find_dates(
    context: BrowserContext,
    postings: list[JobPosting],
    known: dict[int, datetime],
    config: Config,
    now: datetime,
    pause: int,
) -> bool:
    """Open as few of the jobs as possible to learn which are too old, and add them to `known`.

    Each page rules out half of the rest, since a job is never older than one with a lower number.
    Returns False if the site refuses.
    """
    limit = now - timedelta(hours=config.posted_within_hours or 0)
    waiting = sorted((_number(posting), posting.url) for posting in postings)
    if waiting and not known:
        say("  Opening a few of them to see how new they are")
    while True:
        old = max((number for number, date in known.items() if date <= limit), default=0)
        new = min((number for number, date in known.items() if date > limit), default=sys.maxsize)
        waiting = [job for job in waiting if old < job[0] < new]
        if not waiting:
            return True
        console().check()
        number, url = waiting.pop(len(waiting) // 2)
        current_page(context).wait_for_timeout(pause)
        if open_page(context, url) is RunState.PAUSED_BLOCKED:
            return False
        try:
            posted_at = read_job(current_page(context), url).posting.posted_at
        except JobPageError:  # closed, so its neighbours have to tell
            continue
        if posted_at:
            known[number] = posted_at


def _latest_date(posting: JobPosting, known: dict[int, datetime], now: datetime) -> datetime:
    """The latest time that fits, which is when the next job with a known date was posted."""
    later = [number for number in known if number >= _number(posting)]
    return known[min(later)] if later else now


def _number(posting: JobPosting) -> int:
    return int(external_id_from_url(posting.url) or 0)


def distinct_titles(titles: list[str]) -> list[str]:
    """Leave out titles that mean the same, such as "AI Developer" after "AI Engineer"."""
    found: dict[frozenset[str], str] = {}
    for title in titles:
        found.setdefault(frozenset(title_words(title)), title)
    return list(found.values())


def oldest_allowed(config: Config) -> dict[str, datetime]:
    """How old a waiting job may be on each portal. Portals without a limit are left out."""
    now = datetime.now(UTC)
    limits = {site: config.for_sites([site]).posted_within_hours for site in PORTAL_DOMAINS}
    return {site: now - timedelta(hours=hours) for site, hours in limits.items() if hours}


def show_waiting(store: JobStore, config: Config, profile: Profile) -> None:
    rows = store.waiting(filter_hash(config, profile), oldest_allowed(config))
    jobs = {row["id"]: row for row in rows if not is_other_type(row, config)}
    say(f"\n{len(jobs)} job(s) waiting, the best match first.")
    rated = best_first(jobs.values(), config, profile)
    for job, found in rated[:MAX_SHOWN]:
        place = f"{job['title']}, {job['company']}, {job['location']} ({job['portal']})"
        say(f"  {found}: {place}")
    if len(jobs) > MAX_SHOWN:
        say(f"  and {len(jobs) - MAX_SHOWN} more")
    if jobs:
        say("Go through them with: job-copilot --next")
