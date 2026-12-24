"""`--search`: collect new jobs from the portals. Opens search pages only, slowly."""

from collections import Counter
from contextlib import closing
from datetime import UTC, datetime, timedelta

from playwright.sync_api import BrowserContext, Error

from job_copilot.automation.assistant import RunState, open_page
from job_copilot.automation.browser import BrowserError, current_page, open_browser
from job_copilot.automation.job_page import stays_logged_out
from job_copilot.automation.job_search import SEARCH_PAGES, read_results
from job_copilot.browser_commands import browser_problem
from job_copilot.console import say
from job_copilot.core.database import DATABASE_NAME, open_database
from job_copilot.core.filters import Listing, check_search_result, title_words
from job_copilot.core.jobs import JobStore
from job_copilot.core.paths import get_user_data_dir
from job_copilot.core.settings import Config, Profile, filter_hash, load_settings
from job_copilot.core.vault import SessionVault, VaultError

ALL = "all"
PAUSE_MS = 5000  # between two pages, to be gentle with the site and the account
MAX_SHOWN = 30


def find_jobs(site: str) -> int:
    data_dir = get_user_data_dir()
    if not (data_dir / DATABASE_NAME).exists():
        say("No database yet. Run: job-copilot --init")
        return 1
    if site != ALL and site not in SEARCH_PAGES:
        say(f"Search works on: {', '.join(SEARCH_PAGES)}. Other portals will follow.")
        return 1
    problems = 0
    try:
        config = load_settings(data_dir / "config.json", Config)
        profile = load_settings(data_dir / "profile.json", Profile)
        titles = distinct_titles(config.job_titles)
        if not titles:
            say(f"Add job_titles to {data_dir / 'config.json'} first.")
            return 1
        portals = (
            [p for p in SEARCH_PAGES if p in config.enabled_portals] if site == ALL else [site]
        )
        vault = SessionVault(data_dir)
        with closing(open_database(data_dir / DATABASE_NAME)) as conn:
            store = JobStore(conn, config.repost_window_days)
            for portal in portals:
                try:
                    login = vault.load(portal)
                    if login is None:
                        say(f"\nNot logged in to {portal}. Log in, or turn it off in the settings.")
                        say(f"Run: job-copilot --login {portal}")
                        problems += 1
                        continue
                    with open_browser(login) as context:
                        if _search(context, portal, titles, store, config, profile):
                            # Sites renew their login cookies, so keep the newest ones.
                            vault.save(portal, dict(context.storage_state()))
                        else:
                            problems += 1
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
    seen: set[str] = set()
    skipped: Counter[str] = Counter()
    new = 0
    say(f"\nSearching {portal}")
    chosen = store.titles_to_search(portal, titles, config.max_searches_per_run)
    for number, title in enumerate(chosen):
        if number:
            current_page(context).wait_for_timeout(PAUSE_MS * SEARCH_PAGES[portal].pause_factor)
        address = SEARCH_PAGES[portal].address(title, config, profile)
        problem = open_page(context, address)
        if problem is RunState.PAUSED_BLOCKED:
            say("  The site is limiting visits or checking for robots. Try again much later.")
            return False
        if problem is RunState.PAUSED_LOGIN or stays_logged_out(current_page(context), address):
            say(f"  You are not logged in. Run: job-copilot --login {portal}")
            return False
        results = read_results(current_page(context), portal, now)
        store.mark_searched(portal, title)
        say(f"  {title}: {len(results) or 'no'} results")
        for posting in results:
            if posting.url in seen:
                continue
            seen.add(posting.url)
            listing = Listing(
                posting.company,
                posting.title,
                posting.location,
                posting.work_mode,
                posting.posted_at,
            )
            verdict = check_search_result(listing, config, now)
            if verdict.reason:
                skipped[verdict.reason] += 1
            else:
                new += store.record(posting).is_new
    say(f"  {len(seen)} jobs seen, {new} new and suitable at first sight")
    if skipped:
        say("  skipped: " + ", ".join(f"{total} {why}" for why, total in skipped.most_common()))
    return True


def distinct_titles(titles: list[str]) -> list[str]:
    """Leave out titles that mean the same, such as "AI Developer" after "AI Engineer"."""
    found: dict[frozenset[str], str] = {}
    for title in titles:
        found.setdefault(frozenset(title_words(title)), title)
    return list(found.values())


def oldest_allowed(config: Config) -> datetime | None:
    limit = config.posted_within_hours
    return None if limit is None else datetime.now(UTC) - timedelta(hours=limit)


def show_waiting(store: JobStore, config: Config, profile: Profile) -> None:
    rows = store.waiting(filter_hash(config, profile), oldest_allowed(config))
    jobs = {row["id"]: row for row in rows}
    say(f"\n{len(jobs)} job(s) waiting. Their descriptions have not all been checked yet.")
    for job in list(jobs.values())[:MAX_SHOWN]:
        say(f"  {job['title']}, {job['company']}, {job['location']} ({job['portal']})")
    if len(jobs) > MAX_SHOWN:
        say(f"  and {len(jobs) - MAX_SHOWN} more")
    if jobs:
        say("Go through them with: job-copilot --next")
