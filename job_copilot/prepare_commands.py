"""`--prepare`: check the jobs that were found and make resumes for the best ones, without asking.

Also what this shares with applying: the open files and connections, and how a resume is made.
"""

import contextlib
import sqlite3
from collections.abc import Callable, Iterator, Sequence
from contextlib import closing
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit

import httpx2
from playwright.sync_api import BrowserContext, Error, Response

from job_copilot.ai.client import (
    AiClient,
    AiError,
    InvalidAnswerError,
    load_ai_settings,
)
from job_copilot.ai.job_reader import JobReader
from job_copilot.ai.resume_tailor import shows_city, tailor
from job_copilot.ai.skill_linker import SkillLinker, SkillMatcher
from job_copilot.automation.assistant import RunState, open_page
from job_copilot.automation.browser import BrowserError, current_page, open_browser
from job_copilot.automation.company_text import joined, read_company_text
from job_copilot.automation.job_page import (
    JobClosedError,
    JobPage,
    JobPageError,
    company_page,
    loaded_data,
    page_address,
    read_job,
    stays_logged_out,
)
from job_copilot.automation.job_search import SEARCH_PAGES
from job_copilot.browser_commands import (
    browser_problem,
    let_user_log_in,
    logs_in_by_itself,
    tell_limit_reached,
    tell_login_needed,
    wants_to_log_in,
)
from job_copilot.commands import write_resume_pdf
from job_copilot.compiler.latex import LatexError
from job_copilot.console import console, say, tell_phone
from job_copilot.core.ai_models import AiTask
from job_copilot.core.budget import AiBudget, DailyBudgetReachedError
from job_copilot.core.database import DATABASE_NAME, open_database
from job_copilot.core.filters import Listing, is_other_type
from job_copilot.core.job_url import PORTAL_DOMAINS, identify_site
from job_copilot.core.jobs import JobStatus, JobStore
from job_copilot.core.match_score import Match, best_first, match
from job_copilot.core.paths import get_user_data_dir
from job_copilot.core.phone_messages import Kind
from job_copilot.core.resume import BASE_RESUME, Resume, load_resume
from job_copilot.core.resume_versions import VERSIONS, load_versions
from job_copilot.core.settings import Config, Profile, load_settings
from job_copilot.core.skills import for_resume, load_profile, was_refused_since
from job_copilot.core.text import plural
from job_copilot.core.vault import SessionVault, VaultError, session_key
from job_copilot.core.verifier import NOT_READ_THERE, READ_THERE, JobVerifier
from job_copilot.search_commands import ALL, PAUSE_MS, find_jobs, oldest_allowed
from job_copilot.sign_in_commands import is_login_saved

CONFIRM_FIRST = "To apply, first confirm your resume points: job-copilot --confirm-points"
# Jobs opened per portal in one run, so that visits stay few.
MAX_OPENED = 10
MAX_CHECKED = 20  # descriptions to read, which costs little and needs nobody
MAX_REVISITED = 10  # jobs that were read before, to see whether they are still open
REVISIT_HOURS = 6
# What a run reports in one sentence instead of ending with an error.
KNOWN_ERRORS = (
    AiError,
    BrowserError,
    DailyBudgetReachedError,
    JobPageError,
    LatexError,
    OSError,
    ValueError,
    VaultError,
)


@dataclass
class Desk:
    """Everything that work on jobs needs, open for as long as the work takes."""

    data_dir: Path
    config: Config
    profile: Profile
    conn: sqlite3.Connection
    store: JobStore
    budget: AiBudget
    client: AiClient
    verifier: JobVerifier
    gone: set[str] = field(default_factory=set)  # links whose job turned out to be closed

    def is_checked(self, job: sqlite3.Row) -> bool:
        return is_checked(job, self.verifier.filter_hash)

    def match(self, job_id: int) -> Match:
        return match(self.store.get(job_id), self.config, self.profile)

    def waiting(self) -> list[sqlite3.Row]:
        """The jobs to work on, best match first, one row per site that has the job."""
        rows = self.store.waiting(self.verifier.filter_hash, oldest_allowed(self.config))
        offered = [
            row
            for row in rows
            if row["portal"] in self.config.enabled_portals or row["portal"] not in PORTAL_DOMAINS
        ]
        offered = [row for row in offered if not is_other_type(row, self.config)]
        rated = best_first(offered, self.config, self.profile)
        return [row for row, _ in rated]

    def prepared_resume(self, job_id: int) -> tuple[Resume, Path] | None:
        return find_prepared_resume(self.conn, self.data_dir, job_id)

    def full_text(
        self, context: BrowserContext, link: str, job: JobPage, loaded: Sequence[Response]
    ) -> tuple[str, list[str]]:
        """The description to check, and notes on it, while the job's page is open.

        If a portal only passes the job on, the company's own page says what it really asks for.
        Raises JobClosedError if the company does not look for anybody any more.
        """
        address = company_page(current_page(context), link, loaded)
        if address is None:
            return job.description, []
        host = urlsplit(address).hostname
        say(f"  Reading the company's own page: {host}")
        try:
            text = read_company_text(context, address, job.posting.title)
        except JobClosedError:
            raise
        except JobPageError as error:
            say(f"  {error}")
            return job.description, [f"{error} {NOT_READ_THERE}"]
        return joined(job.description, text), [f"{READ_THERE} {host}."]

    def make_resume(self, job_id: int) -> tuple[Resume, Path]:
        """The one-page resume for a checked job: the prepared one, or a new one."""
        if prepared := self.prepared_resume(job_id):
            return prepared
        job = self.store.get(job_id)
        base, versions = load_resume(self.data_dir), load_versions(self.data_dir)
        needs = self.verifier.requirements(job_id)
        self.verifier.learn_skills(job_id)
        covered = for_resume(needs.required_skills, self.profile)
        resume = tailor(self.client, base, versions, job["title"], job["jd_text"], covered)
        listing = Listing(job["company"], job["title"], job["location"], job["work_mode"])
        city = shows_city(resume.contact.city, needs, listing)
        pdf = write_resume_pdf(resume, job["company"], job["title"], show_city=city)
        content = resume.model_dump_json()
        self.store.add_resume(
            job_id, BASE_RESUME.name, content, str(pdf), self.client.model_for(AiTask.RESUME)
        )
        return resume, pdf


def is_checked(job: sqlite3.Row, current_filter_hash: str) -> bool:
    """Whether the description was read and suits the user, with the settings as they are."""
    return (
        job["status"] == JobStatus.READY
        and job["filter_hash"] == current_filter_hash
        and bool(job["jd_text"] and job["requirements_json"])
    )


def find_prepared_resume(
    conn: sqlite3.Connection, data_dir: Path, job_id: int
) -> tuple[Resume, Path] | None:
    """The resume made for this job, unless the user changed theirs or refused a skill since."""
    row = conn.execute(
        "SELECT content_json, pdf_path, created_at FROM tailored_resumes WHERE job_id = ?"
        " ORDER BY id DESC LIMIT 1",
        (job_id,),
    ).fetchone()
    if row is None or not Path(row["pdf_path"]).is_file():
        return None
    made = datetime.fromisoformat(row["created_at"]).timestamp()
    sources = (data_dir / BASE_RESUME, data_dir / VERSIONS)
    if any(path.exists() and int(path.stat().st_mtime) > made for path in sources):
        return None
    if was_refused_since(conn, row["created_at"], row["content_json"]):
        return None
    try:
        return Resume.model_validate_json(row["content_json"]), Path(row["pdf_path"])
    except ValueError:  # saved by an older version
        return None


@contextlib.contextmanager
def open_desk() -> Iterator[Desk]:
    data_dir = get_user_data_dir()
    config = load_settings(data_dir / "config.json", Config)
    with (
        closing(open_database(data_dir / DATABASE_NAME)) as conn,
        httpx2.Client(timeout=60) as http,
    ):
        budget = AiBudget(conn, config.daily_ai_budget_usd, on_reached=tell_limit_reached)
        client = AiClient(load_ai_settings(data_dir), budget, http, tell=say)
        profile = load_profile(data_dir, conn)
        skills = SkillMatcher(conn, profile, SkillLinker(client), say)
        verifier = JobVerifier(conn, config, profile, JobReader(client), skills.learn)
        store = JobStore(conn, config.repost_window_days)
        yield Desk(data_dir, config, profile, conn, store, budget, client, verifier)


@contextlib.contextmanager
def browser_for(link: str, *, may_ask: bool = False) -> Iterator[BrowserContext]:
    """A browser window with the login for this link's site: the saved one, or one made now."""
    site, key = identify_site(link), session_key(link)
    vault = SessionVault(get_user_data_dir())
    login = vault.load(key)
    is_missing = login is None and site in PORTAL_DOMAINS
    log_in_first = f"Log in first. Run: job-copilot --login {site}"
    if is_missing and not is_login_saved() and not (may_ask and wants_to_log_in(None, site)):
        raise BrowserError(log_in_first)
    with open_browser(login) as context:
        if is_missing and not let_user_log_in(context, site, may_ask=may_ask):
            raise BrowserError(log_in_first)
        yield context
        if (login is not None or is_missing) and context.pages:
            # Sites renew their login cookies, so keep the newest ones.
            vault.save(key, dict(context.storage_state()))


def pauses(context: BrowserContext, link: str) -> Callable[[], None]:
    """Call the result before each visit to this site. It waits, except the first time."""
    search = SEARCH_PAGES.get(identify_site(link))
    pause = PAUSE_MS * (search.pause_factor if search else 1)
    waits = iter([0])

    def before_visit() -> None:
        if time := next(waits, pause):
            current_page(context).wait_for_timeout(time)

    return before_visit


def find_and_check() -> int:
    """Look for new jobs, then read what they ask for, so that only suitable ones are shown."""
    has_problems = find_jobs(ALL) != 0
    say("\nReading what the new jobs ask for")
    return 1 if prepare_jobs(with_resumes=False) != 0 or has_problems else 0


def check_jobs() -> int:
    return prepare_jobs(with_resumes=False)


def prepare_jobs(*, with_resumes: bool = True) -> int:
    """Check the jobs that wait, and make resumes for the best of them. Asks nothing."""
    data_dir = get_user_data_dir()
    if not (data_dir / DATABASE_NAME).exists():
        say("No database yet. Run: job-copilot --init")
        return 1
    try:
        if with_resumes and load_resume(data_dir).unconfirmed:
            say(CONFIRM_FIRST)
            return 1
        with open_desk() as desk:
            known = {row["id"] for row in desk.waiting() if desk.is_checked(row)}
            try:
                try:
                    problems = _check_waiting(desk)
                finally:  # also of those before the AI limit was reached
                    _tell_new_jobs(desk, known)
                ready = _make_resumes(desk) if with_resumes else 0
                rows = {row["id"]: desk.is_checked(row) for row in desk.waiting()}
            finally:
                say(f"AI cost: ${desk.budget.spent_here():.5f}")
    except Error as error:
        say(browser_problem(error))
        return 1
    except KNOWN_ERRORS as error:
        say(error)
        return 1
    if not with_resumes:
        suitable = sum(rows.values())
        say(f"\n{suitable} job(s) suit you, by what their descriptions ask for.")
        if left := len(rows) - suitable:
            say(f"{left} more are not checked yet. A run reads up to {MAX_CHECKED} for each site.")
    elif ready:
        say(f"\n{ready} job(s) are checked and have a resume.")
        say("Go through them with: job-copilot --next")
    else:
        say("\nNo suitable job is ready yet. Run: job-copilot --search")
    return 1 if problems else 0


def _tell_new_jobs(desk: Desk, known: set[int]) -> None:
    """Notify the phone of the jobs that turned out to suit the user just now, best first."""
    new = [row for row in desk.waiting() if desk.is_checked(row) and row["id"] not in known]
    if not new:
        return
    best = new[0]
    text = f"{best['title']}, {best['company']} ({desk.match(best['id']).percent}% match)"
    if len(new) > 1:
        text += f" and {len(new) - 1} more"
    suits = "suits" if len(new) == 1 else "suit"
    tell_phone(Kind.JOBS, f"{plural(len(new), 'new job')} {suits} you", text, "jobs/waiting")


def _check_waiting(desk: Desk) -> int:
    """Read and check the jobs that were only found so far. Returns how many sites refused."""
    unchecked = [row for row in desk.waiting() if not desk.is_checked(row)]
    # Company sites give the text with the list, and a job may have been read before.
    known = {row["id"]: row for row in unchecked if row["jd_text"]}
    for row in known.values():
        console().check()
        _check(desk, row["id"], row["jd_text"])

    problems = 0
    sites: dict[str, list[sqlite3.Row]] = {}
    for row in unchecked:
        if row["id"] not in known:
            sites.setdefault(session_key(row["url"]), []).append(row)
    revisits = _links_to_revisit(desk)
    for key in dict.fromkeys([*sites, *revisits]):
        links = [row["url"] for row in sites.get(key, [])[:MAX_CHECKED]]
        try:
            if not _check_on_site(desk, links, revisits.get(key, [])):
                problems += 1
        except (BrowserError, VaultError) as error:
            say(error)
            problems += 1
        except Error as error:
            say(browser_problem(error))
            problems += 1
    return problems


def _links_to_revisit(desk: Desk) -> dict[str, list[str]]:
    """Per site, the jobs that suit the user or were started, if nobody saw them open lately."""
    since = datetime.now(UTC) - timedelta(hours=REVISIT_HOURS)
    waiting = [row["id"] for row in desk.waiting() if desk.is_checked(row)]
    sites: dict[str, list[str]] = {}
    for job_id in dict.fromkeys([*waiting, *desk.store.started_and_open()]):
        # A company without a portal lists its open jobs, and `close_missing` compares them.
        for link in desk.store.not_seen_since(job_id, since):
            if identify_site(link) in desk.config.enabled_portals:
                sites.setdefault(session_key(link), []).append(link)
    return {site: links[:MAX_REVISITED] for site, links in sites.items()}


def _look_again(desk: Desk, context: BrowserContext, link: str, job_id: int) -> None:
    """Whether a job that was read before is still open, on the page that was just opened."""
    try:
        read_job(current_page(context), link)
    except JobClosedError as error:
        desk.gone.add(link)
        portals = desk.config.enabled_portals
        if any(x not in desk.gone for x in desk.store.links(job_id) if identify_site(x) in portals):
            return  # it may still be open under another link
        job = desk.store.get(job_id)
        say(f"\n{job['title']}, {job['company']}\n{error}")
        desk.store.close(job_id, str(error))
        return
    except JobPageError:
        pass  # that proves nothing, so it is looked at again later
    desk.store.mark_seen(job_id)


def _check_on_site(desk: Desk, links: list[str], revisits: Sequence[str] = ()) -> bool:
    """Read new jobs, and look whether known ones are still open. Returns whether the site let us.

    The known ones come first, since the user may apply to them at any moment.
    """
    every = [*revisits, *links]
    with browser_for(every[0]) as context:
        before_visit = pauses(context, every[0])
        for number, link in enumerate(every):
            is_known = number < len(revisits)
            job_id = desk.store.find(link)
            if job_id is None:
                continue
            if not is_known and not desk.store.should_process(job_id, desk.verifier.filter_hash):
                continue  # handled meanwhile, as a copy on another site
            before_visit()
            console().check()
            address = page_address(link)
            with loaded_data(context) as loaded:
                problem = open_page(context, address)
                if problem is RunState.PAUSED_BLOCKED:
                    say("The site is limiting visits or checking for robots, so it was left alone.")
                    return False
                is_out = bool(problem) or stays_logged_out(current_page(context), link)
                if is_out and logs_in_by_itself(context, link):
                    problem = open_page(context, address)
                    is_out = bool(problem) or stays_logged_out(current_page(context), link)
                if is_out:
                    say(f"You are not logged in. Run: job-copilot --login {session_key(link)}")
                    tell_login_needed(session_key(link))
                    return False
                if is_known:
                    _look_again(desk, context, link, job_id)
                    continue
                try:
                    job = read_job(current_page(context), link)
                    job_id = desk.store.record(job.posting).job_id
                    if not desk.store.should_process(job_id, desk.verifier.filter_hash):
                        continue
                    text, notes = job.description, list[str]()
                    if desk.verifier.first_look(job_id, text).passed:
                        text, notes = desk.full_text(context, link, job, loaded)
                except JobPageError as error:
                    say(f"\n{link}\n{error}")
                    desk.store.set_status(job_id, JobStatus.FAILED, detail=str(error))
                    continue
            _check(desk, job_id, text, notes)
    return True


def _check(desk: Desk, job_id: int, text: str, notes: Sequence[str] = ()) -> None:
    job = desk.store.get(job_id)
    say(f"\n{job['title']}, {job['company'] or 'company not shown'}, {job['location']}")
    try:
        verdict = desk.verifier.verify(job_id, text, notes)
    except InvalidAnswerError as error:
        say(error)
        desk.store.set_status(job_id, JobStatus.FAILED, detail=str(error))
        return
    if verdict.passed:
        fit = desk.match(job_id)
        say(f"PROCEED\nMatch: {fit}. {' '.join(fit.reasons)}")
    else:
        say(f"SKIP: {verdict.reason}\n{verdict.detail}")


def _make_resumes(desk: Desk) -> int:
    """Returns how many checked jobs have a resume now."""
    checked = {row["id"]: row for row in desk.waiting() if desk.is_checked(row)}
    ready = 0
    for job_id, job in list(checked.items())[: desk.config.resumes_in_advance]:
        console().check()
        if desk.prepared_resume(job_id) is None:
            say(f"\nMaking a resume for {job['title']}, {job['company']}")
            try:
                desk.make_resume(job_id)
            except InvalidAnswerError as error:
                say(error)  # tried again when the user applies
                continue
        ready += 1
    return ready
