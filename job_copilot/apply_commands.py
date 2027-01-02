"""`--apply` and `--next`: from reading a job to the point where the user submits."""

import contextlib
import itertools
import sqlite3
import time
import webbrowser
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import Enum, auto
from pathlib import Path

from playwright.sync_api import BrowserContext, Error, Page, Response

from job_copilot.ai.client import InvalidAnswerError
from job_copilot.ai.email_writer import write_email
from job_copilot.automation.assistant import (
    Ask,
    Report,
    RunState,
    Typed,
    email_instead_of_form,
    fill_open_form,
    find_problem,
    go_to_form,
    is_unreachable,
    open_company_page,
    open_page,
)
from job_copilot.automation.browser import BrowserError, current_page, open_browser
from job_copilot.automation.ending import (
    ApplicationEndedError,
    Ending,
    How,
    Watch,
    describe,
    steady_ending,
)
from job_copilot.automation.form_filler import upload_file
from job_copilot.automation.form_reader import read_form
from job_copilot.automation.job_page import (
    JobClosedError,
    JobPageError,
    company_page,
    loaded_data,
    page_address,
    read_job,
    stays_logged_out,
)
from job_copilot.automation.naukri import replace_profile_resume
from job_copilot.automation.open_fields import open_fields
from job_copilot.browser_commands import (
    GO_ON,
    answer_book,
    ask_about_check,
    browser_problem,
    describe_report,
    let_user_log_in,
    show_report,
    wants_to_log_in,
)
from job_copilot.commands import print_requirements
from job_copilot.console import YES_NO, ask_user, say, tell_phone
from job_copilot.core.answers import AnswerBook
from job_copilot.core.application_email import (
    EmailError,
    build_email,
    find_application_email,
    load_gmail_account,
    save_email_file,
    save_gmail_draft,
)
from job_copilot.core.application_link import find_application_link
from job_copilot.core.database import DATABASE_NAME
from job_copilot.core.filters import Reason
from job_copilot.core.job_url import (
    ATS_DOMAINS,
    PORTAL_DOMAINS,
    application_form,
    identify_site,
)
from job_copilot.core.jobs import JobStatus, JobStore
from job_copilot.core.paths import get_user_data_dir
from job_copilot.core.phone_messages import Kind
from job_copilot.core.resume import Contact, Resume, load_resume
from job_copilot.core.settings import Config, load_settings, save_settings
from job_copilot.core.site_login import is_company_page
from job_copilot.core.skills import skills_to_enter
from job_copilot.core.text import plural
from job_copilot.core.vault import SessionVault, VaultError, session_key
from job_copilot.core.verifier import source_notes
from job_copilot.document_commands import LetterForForm
from job_copilot.prepare_commands import (
    CONFIRM_FIRST,
    KNOWN_ERRORS,
    MAX_OPENED,
    Desk,
    browser_for,
    open_desk,
    pauses,
)
from job_copilot.reply_commands import ConfirmationMail, find_confirmations
from job_copilot.sign_in_commands import is_login_saved, saved_sign_in

_PRESS_APPLY = {
    "linkedin": "Press Easy Apply or Apply in the browser window. That opens a form and sends "
    "nothing yet.",
    "indeed": "Press Apply with Indeed or Apply on company site in the browser window. That opens "
    "a form\nand sends nothing yet.",
    "unstop": "Unstop can send your application as soon as you press Quick Apply, with the resume "
    "and details in\nyour Unstop profile. If a form opens instead, nothing is sent yet and "
    "JobCopilot helps to fill it in.\nWhen you are ready, press Quick Apply in the browser window.",
    "ycombinator": "Press Apply in the browser window. You may have to log in once more, and then "
    "write\na short message to the founders.",
    "naukri": "Naukri can send your application as soon as you press Apply, with the resume saved "
    "in your\nNaukri profile.\n"
    "When you are ready, press Apply in the browser window and answer Naukri's questions.",
    **{
        site: f"{name} can send your application as soon as you press Apply, with the resume saved "
        f"in your\n{name} profile. To use the one made for this job, put it in the profile first.\n"
        f"When you are ready, press Apply in the browser window and answer {name}'s questions."
        for site, name in (
            ("hirist", "Hirist"),
            ("instahyre", "Instahyre"),
            ("cutshort", "Cutshort"),
        )
    },
}
# These send the resume in the user's profile and ask their questions in their own way, which is
# left to the user.
_SENDS_PROFILE = ("naukri", "hirist", "instahyre", "cutshort")
GMAIL_DRAFTS = "https://mail.google.com/mail/#drafts"
# How long to look for a confirmation by email after the window was closed.
CLOSED_WAIT_SECONDS = 120
MAX_UNANSWERED = 2  # sites in a row, which means that the connection is gone
_NOT_LET_IN = (
    "Sites decide this by the connection and the browser, so it most likely has nothing to do with "
    "you. If you want this job, try its page on another network, such as your phone's."
)


class Outcome(Enum):
    HANDLED = auto()  # the user had the chance to submit
    SENT = auto()  # JobCopilot saw that it was sent
    OVER = auto()  # it cannot be sent any more, such as for a closed job
    SKIPPED = auto()
    BLOCKED = auto()  # the site lets nobody in now, but others may
    STOPPED = auto()  # nothing more can or should be done now


def apply_to_job(link: str) -> int:
    def work(desk: Desk) -> Outcome:
        try:
            with browser_for(link, may_ask=True) as context:
                outcome = _apply(desk, context, link)
        except JobClosedError as error:
            _leave_out(desk, link, error)
            outcome = Outcome.OVER
        if outcome is not Outcome.OVER:
            return outcome
        say("\nGoing on with the next job that suits you.")
        return _work_through_list(desk)

    return _run(work)


def apply_to_next() -> int:
    """Go through the jobs that `--search` found, best match first."""
    return _run(_work_through_list)


def _run(work: Callable[[Desk], Outcome]) -> int:
    if not (get_user_data_dir() / DATABASE_NAME).exists():
        say("No database yet. Run: job-copilot --init")
        return 1
    try:
        with open_desk() as desk:
            return 1 if work(desk) in (Outcome.STOPPED, Outcome.BLOCKED) else 0
    except Error as error:
        say(browser_problem(error))
    except KNOWN_ERRORS as error:
        say(error)
    return 1


def _work_through_list(desk: Desk) -> Outcome:
    """The user's priority links in their order, then the jobs from the search."""
    if load_resume(desk.data_dir).unconfirmed:
        say(CONFIRM_FIRST)
        return Outcome.STOPPED

    def is_waiting(link: str) -> bool:
        job_id = desk.store.find(link)
        return job_id is None or desk.store.should_process(job_id, desk.verifier.filter_hash)

    find_confirmations(desk.conn, desk.data_dir)
    found = False
    links = [link for link in desk.config.priority_urls if _is_link(link) and is_waiting(link)]
    for site, group in itertools.groupby(links, identify_site):
        if _is_open(desk, site):
            found = True
            say("\nYour priority links come first.")
            if not _go_through(desk, list(group), is_priority=True):
                return Outcome.STOPPED

    if len(together := _can_be_filled_together(desk)) > 1:
        found = True
        _announce(desk, together)
        _fill_together(desk, together)

    # Site by site, so that each needs one window, starting where the best job is.
    for portal in dict.fromkeys(row["portal"] for row in desk.waiting()):
        links = [row["url"] for row in desk.waiting() if row["portal"] == portal][:MAX_OPENED]
        if links and _is_open(desk, portal):
            found = True
            if not _go_through(desk, links):
                return Outcome.STOPPED
    if found:
        say("\nThat is all for this round. Run --next again, or --search for new jobs.")
    else:
        say("No jobs to go through. Run: job-copilot --search")
        say("If you reached today's limit for a site, it continues tomorrow.")
    return Outcome.HANDLED


def _can_be_filled_together(desk: Desk) -> list[sqlite3.Row]:
    """Checked jobs with a finished resume, and a form that JobCopilot can open by itself."""
    jobs = {
        row["id"]: row
        for row in desk.waiting()
        if application_form(row["url"])
        and desk.is_checked(row)
        and not find_application_email(row["jd_text"])
        and desk.prepared_resume(row["id"])
    }
    return list(jobs.values())[: desk.config.forms_at_once]


def _announce(desk: Desk, jobs: list[sqlite3.Row]) -> None:
    say(f"\n{len(jobs)} jobs on company sites have a finished resume. Filling in all of them now:")
    for number, job in enumerate(jobs, start=1):
        place = f"{job['company']}, {job['location']}"
        say(f"{number}. {job['title']}, {place} ({desk.match(job['id'])})")


@dataclass
class _OpenForm:
    """An application that is filled in and waits for the user in its own tab."""

    job_id: int
    name: str
    company: str
    page: Page
    typed: Typed
    watch: Watch


def _fill_together(desk: Desk, jobs: list[sqlite3.Row]) -> None:
    """Fill in each form in its own tab, then let the user check and submit them in any order."""
    with open_browser() as context:
        forms = [form for job in jobs if (form := _fill_in_tab(desk, context, job))]
        if forms:
            _review(desk, context, forms)


def _answer_book(desk: Desk, resume: Resume, job: sqlite3.Row) -> AnswerBook:
    needs = desk.verifier.requirements(job["id"]).required_skills
    # The groups of the user's own resume: the one for the job leaves some out and adds words.
    groups = load_resume(desk.data_dir).skills
    skills = skills_to_enter(needs, job["jd_text"], groups, desk.profile)
    return answer_book(desk.conn, resume, desk.profile, desk.config, desk.client, skills)


def _fill_in_tab(desk: Desk, context: BrowserContext, job: sqlite3.Row) -> _OpenForm | None:
    name = f"{job['title']}, {job['company']}"
    say(f"\n{name}")
    prepared, address = desk.prepared_resume(job["id"]), application_form(job["url"])
    if prepared is None or address is None:
        return None
    resume, pdf = prepared
    if context.pages:
        context.new_page()
    reports: list[Report] = []
    try:
        if open_company_page(context, address):
            say("The site asks for a login or a check, so this one is left for later.")
            return None
        page = current_page(context)
        if ending := steady_ending(page):
            _record(desk, job["id"], ending)
            return None
        if not read_form(page):
            gone = "No form was found. The job may be closed."
            say(gone)
            desk.store.set_status(job["id"], JobStatus.FAILED, detail=gone)
            return None
        # Some sites keep every answer at once, and the user may submit at any moment.
        desk.store.set_status(job["id"], JobStatus.AWAITING_REVIEW)
        book = _answer_book(desk, resume, job)
        fill_open_form(
            context,
            book,
            lambda _, report: reports.append(report),
            company=job["company"],
            resume=pdf,
            letter=LetterForForm(desk, job["id"]),
        )
        page = current_page(context)
    except ApplicationEndedError as over:
        _record(desk, job["id"], over.ending)
        return None
    except (Error, ValueError) as error:
        say(browser_problem(error) if isinstance(error, Error) else error)
        return None
    if reports:
        describe_report(reports[-1])
    typed = Typed(page, read_form(page))
    return _OpenForm(job["id"], name, job["company"], page, typed, Watch(page))


def _review(desk: Desk, context: BrowserContext, forms: list[_OpenForm]) -> None:
    """Until every application has ended, or the user is done."""
    book = AnswerBook(desk.conn, load_resume(desk.data_dir).contact, desk.profile)
    turns = itertools.count()

    def look() -> str | None:
        """One tab at a time, so that the page the user works in is never slowed down."""
        form = forms[next(turns) % len(forms)]
        form.typed.look()
        return str(form.job_id) if form.watch.look() else None

    while forms:
        listed = "\n".join(f"- {form.name}" for form in forms)
        question = (
            f"\n{plural(len(forms), 'application')} filled in, each in its own tab:\n{listed}\n"
            "Check every answer, fill in what is left and submit them yourself, in any order.\n"
            "JobCopilot notices what was sent. Continue here when you are done."
        )
        try:
            forms[0].page.bring_to_front()
            noticed = ask_user(
                current_page(context),
                question,
                (),
                look,
                kind=Kind.APPLICATION,
                job=plural(len(forms), "application"),
                fields=open_fields((form.page, form.name) for form in forms),
            )
        except (BrowserError, Error):  # the window was closed
            noticed = ""
        for form in [form for form in forms if str(form.job_id) == noticed]:
            say(f"\n{form.name}")
            if form.watch.ending:
                _record(desk, form.job_id, form.watch.ending)
            form.typed.remember(book, form.company)
            forms.remove(form)
        if not noticed:
            break
    for form in forms:
        form.typed.remember(book, form.company)
        if _yes(context, f"\nDid you submit the application to {form.name}?"):
            _mark_applied(desk, form.job_id, "Marked as applied.")
        else:
            say("Not marked as applied. It stays under To confirm.")


def _mark_applied(desk: Desk, job_id: int, message: str, detail: str | None = None) -> None:
    desk.store.set_status(job_id, JobStatus.APPLIED, detail=detail)
    say(message)


def _turn_down(desk: Desk, job_id: int) -> Outcome:
    desk.store.set_status(job_id, JobStatus.SKIPPED_BY_USER)
    say("Left out. It will not be shown again.")
    return Outcome.OVER


def _record(desk: Desk, job_id: int, ending: Ending) -> Outcome:
    """Keep how an application ended, so that the user does not have to."""
    if ending.how is How.SENT:
        found = describe(ending)
        job = desk.store.get(job_id)
        text = f"{job['title']}. It is marked as applied."
        tell_phone(Kind.APPLICATION, f"Sent: {job['company']}", text, "jobs/applied")
        _mark_applied(desk, job_id, f"{found}\nMarked as applied.", detail=found)
        return Outcome.SENT
    desk.store.set_status(job_id, JobStatus.FAILED, detail=describe(ending))
    say(f"{describe(ending)}\nIt is left out, and stays under Closed or failed.")
    if ending.how is How.BLOCKED:
        say(_NOT_LET_IN)
    return Outcome.OVER


def _leave_out(desk: Desk, link: str, error: Exception) -> None:
    say(f"\n{link}\n{error}")
    if (job_id := desk.store.find(link)) is None:
        return
    if desk.store.get(job_id)["status"] != JobStatus.APPLIED:
        desk.store.set_status(job_id, JobStatus.FAILED, detail=str(error))


def _is_open(desk: Desk, portal: str) -> bool:
    """Whether today's limit still allows applications there."""
    started = len(desk.store.started_today(portal))
    return portal not in PORTAL_DOMAINS or started < desk.config.applications_per_day(portal)


def _is_link(text: str) -> bool:
    try:
        identify_site(text)
    except ValueError as error:
        say(f"Skipping a priority link. {error}")
        return False
    return True


def _go_through(desk: Desk, links: list[str], *, is_priority: bool = False) -> bool:
    """Work on links of one site. Returns whether to go on with other sites."""
    # Employers on the same system each have their own login, so each gets a window.
    for key in dict.fromkeys(map(session_key, links)):
        group = [link for link in links if session_key(link) == key]
        with browser_for(group[0], may_ask=True) as context:
            if not _go_through_window(desk, context, group, is_priority=is_priority):
                return False
    return True


def _go_through_window(
    desk: Desk, context: BrowserContext, links: list[str], *, is_priority: bool
) -> bool:
    before_visit = pauses(context, links[0])
    unanswered = 0
    for link in links:
        try:
            outcome = _apply(
                desk,
                context,
                link,
                from_list=True,
                is_priority=is_priority,
                before_visit=before_visit,
            )
        except (InvalidAnswerError, JobPageError) as error:
            _leave_out(desk, link, error)
            continue
        except Error as error:
            unanswered += 1
            if not is_unreachable(error) or unanswered >= MAX_UNANSWERED:
                raise
            say(f"\n{link}\nThe site did not answer, so this job is left for later.")
            continue
        unanswered = 0
        if outcome is Outcome.STOPPED:
            return False
        if outcome is Outcome.BLOCKED:
            break
        if outcome is Outcome.SKIPPED:
            continue
        if not context.pages:
            return False
        if not _is_open(desk, identify_site(link)):
            break
        done = context.pages
        context.new_page()  # leave the finished application open
        if outcome is Outcome.OVER:
            for page in done:
                page.close()
    return True


def _apply(
    desk: Desk,
    context: BrowserContext,
    link: str,
    *,
    from_list: bool = False,
    is_priority: bool = False,
    before_visit: Callable[[], None] = lambda: None,
) -> Outcome:
    store, verifier = desk.store, desk.verifier
    known = store.find(link) if from_list else None
    is_agreed = known is not None and desk.is_checked(store.get(known))
    if known is not None and is_agreed:
        job = store.get(known)
        say(f"\n{job['title']}, {job['company'] or 'company not shown'}, {job['location']}")
        fit = desk.match(known)
        say(f"Match: {fit}. {' '.join(fit.reasons)}")

    before_visit()
    with loaded_data(context) as loaded:
        problem = open_page(context, page_address(link))
        if problem is RunState.PAUSED_BLOCKED:
            answer = ask_about_check(context)
            if answer == "skip":
                say(f"\n{link}\nThe site lets nobody in now, so its jobs are left for later.")
                return Outcome.BLOCKED
            if answer != "continue":
                say("The site is limiting visits or checking for robots. Try again much later.")
                return Outcome.STOPPED
        is_logged_out = problem is RunState.PAUSED_LOGIN or stays_logged_out(
            current_page(context), link
        )
        if is_logged_out and not _logged_in_again(context, link):
            say(f"You are not logged in. Run: job-copilot --login {session_key(link)}")
            return Outcome.STOPPED
        page = read_job(current_page(context), link)
    posting = page.posting
    if not is_agreed:
        say(f"\n{posting.title}, {posting.company or 'company not shown'}, {posting.location}")

    job_id = store.record(posting).job_id
    was_started = store.get(job_id)["status"] == JobStatus.AWAITING_REVIEW
    if _already_handled(store, job_id, from_list=from_list):
        return Outcome.SKIPPED

    started = store.started_today(posting.portal)
    limit = desk.config.applications_per_day(posting.portal)
    if posting.portal in PORTAL_DOMAINS and job_id not in started and len(started) >= limit:
        say(
            f"You already started {len(started)} application(s) on {posting.portal} today. "
            "Continue tomorrow, so your account stays safe."
        )
        return Outcome.STOPPED

    spent = desk.budget.spent_here()
    try:
        # A description that was checked before is not read again, even if a word changed since.
        job = store.get(job_id)
        description, notes = page.description, list[str]()
        if desk.is_checked(job):
            description, notes = job["jd_text"], source_notes(job)
        elif not from_list or verifier.first_look(job_id, description).passed:
            description, notes = desk.full_text(context, link, page, loaded)
        verdict = verifier.verify(job_id, description, notes)
        if not verdict.passed or not is_agreed:
            say("PROCEED" if verdict.passed else f"SKIP: {verdict.reason}\n{verdict.detail}")
            for note in verdict.notes:
                say(f"  note: {note}")
        asks_anyway = not from_list or is_priority
        # The age limit is for choosing jobs, not for giving up an application that was begun.
        is_too_old = verdict.reason is Reason.TOO_OLD and not was_started
        if is_too_old or (not verdict.passed and not asks_anyway):
            return Outcome.SKIPPED
        if not verdict.passed:
            say("This job does not suit you, but you asked for it yourself, so it goes on.")
        if load_resume(desk.data_dir).unconfirmed:
            say(CONFIRM_FIRST)
            return Outcome.STOPPED
        if from_list and not is_agreed:
            fit = desk.match(job_id)
            say(f"Match: {fit}. {' '.join(fit.reasons)}")
        print_requirements(verifier.requirements(job_id))
        resume, pdf = desk.make_resume(job_id)
    finally:
        say(f"AI cost: ${desk.budget.spent_here() - spent:.5f}")
    return _apply_with(desk, context, link, job_id, resume, pdf, loaded)


def _logged_in_again(context: BrowserContext, link: str) -> bool:
    """The saved login has ended. Let the user log in, and come back to the job."""
    site = identify_site(link)
    if site not in PORTAL_DOMAINS:
        return False
    if not is_login_saved() and not wants_to_log_in(current_page(context), site):
        return False
    if not let_user_log_in(context, site):
        return False
    problem = open_page(context, page_address(link))
    return problem is None and not stays_logged_out(current_page(context), link)


def _apply_with(
    desk: Desk,
    context: BrowserContext,
    link: str,
    job_id: int,
    resume: Resume,
    pdf: Path,
    loaded: Sequence[Response],
) -> Outcome:
    """Help with the application itself, once its resume is made.

    `loaded` is what the job's page loaded about it.
    """
    store, portal = desk.store, identify_site(link)
    job = store.get(job_id)
    title: str = job["title"]
    company: str = job["company"]
    name = f"{title}, {company}"
    # From here on the user may submit at any moment, so never lose track of the job.
    store.set_status(job_id, JobStatus.AWAITING_REVIEW)
    by_email = False
    is_sent: bool | None = None
    is_unwanted = False
    watch: Watch | None = None
    confirmation = ConfirmationMail.of(desk.data_dir, resume.contact.email, company, title)
    try:
        address = find_application_email(job["jd_text"])
        elsewhere = company_page(current_page(context), link, loaded)
        if portal == "naukri" and not elsewhere:
            _offer_profile_resume(desk, context, pdf, resume.contact.name)
        form = application_form(link)
        if not elsewhere and not form and portal in PORTAL_DOMAINS:
            # Anybody can write a link into an advert, so an unknown one is not opened unasked.
            elsewhere = find_application_link(job["jd_text"], link)
            may_open = bool(elsewhere) and _is_known(elsewhere or "", company)
        else:
            may_open = bool(elsewhere)  # where the portal's own Apply button leads
        if may_open and elsewhere:
            say(f"\n{company or 'The company'} takes applications on its own page:\n{elsewhere}")
            if address:
                say(f"It also takes them by email, at {address}.")
            open_company_page(context, application_form(elsewhere) or elsewhere)
        elif form or portal not in PORTAL_DOMAINS:
            if form and form != link:
                open_company_page(context, form)
        else:
            question, intro = _PRESS_APPLY[portal], ""
            choices: tuple[str, ...] = ("form", _UNWANTED)
            if elsewhere:
                choices = ("link", *choices)
                intro += f"The advert asks to apply on another page:\n{elsewhere}\n"
                intro += "Choose link to have it filled in, if you trust that address.\n"
            if address:
                choices = ("email", *choices)
                intro += f"This job takes applications by email, at {address}.\n"
                intro += "Choose email to have it prepared.\n"
            if intro:
                question = f"\n{intro}Or use the form here: {question}"
            # Some sites send it as soon as Apply is pressed.
            watch = Watch(current_page(context))
            watch.look_in_mail = confirmation
            notice = _notice(watch, _pressed_apply(context))
            answer = ask_user(
                current_page(context), question, choices, notice, job=f"{title}, {company}"
            )
            watch.stop_if_over()
            if answer == _UNWANTED:
                return _turn_down(desk, job_id)
            by_email = answer.casefold() == "email"
            if elsewhere and answer.casefold() == "link":
                open_company_page(context, application_form(elsewhere) or elsewhere)
        on_portal = identify_site(current_page(context).url) in _SENDS_PROFILE
        has_way_in = not by_email and not on_portal and go_to_form(context, title)
        if not (by_email or on_portal) and (ending := steady_ending(current_page(context))):
            raise ApplicationEndedError(ending)
        no_form = not (by_email or on_portal or has_way_in)
        if no_form and (found := email_instead_of_form(context)):
            address = found
            say(f"This page has no form, but takes applications by email, at {address}.")
            by_email = True
        elif no_form and address and not watch and not read_form(current_page(context)):
            by_email = True
        if by_email and address:
            needs = desk.verifier.requirements(job_id)
            body = write_email(desk.client, resume, job["jd_text"], needs, title, company)
            _prepare_email(desk.data_dir, resume.contact, address, title, body, pdf)
        elif not on_portal:
            book = _answer_book(desk, resume, job)
            vault = SessionVault(desk.data_dir)
            keep_login = _login_keeping_report(context, vault)

            def report(page: Page, shown: Report) -> None:
                nonlocal is_sent, is_unwanted
                if shown.state is not RunState.PAUSED_REVIEW:
                    keep_login(page, shown)
                    return
                describe_report(shown)
                typed = Typed(page, read_form(page))
                if shown.watch:
                    shown.watch.look_in_mail = confirmation
                answer = _ask_if_sent(context, name, shown.watch, typed, shown)
                typed.remember(book, company)
                shown.goes_on = answer == GO_ON
                is_sent = None if shown.goes_on else _is_yes(answer)
                is_unwanted = answer == _UNWANTED

            letter = LetterForForm(desk, job_id)
            sign_in = saved_sign_in(context, desk.conn, desk.data_dir, book, company)

            def log_in(context: BrowserContext) -> bool:
                if sign_in is None or not sign_in(context):
                    return False
                _keep_login(context, vault)
                return True

            fill_open_form(
                context,
                book,
                report,
                company=company,
                resume=pdf,
                letter=letter,
                sign_in=log_in,
            )
        if by_email:
            say("The job is under To confirm. Mark it as applied there once the email is sent.")
            return Outcome.HANDLED
        if is_sent is None:
            is_sent = _is_yes(_ask_if_sent(context, name, watch))
            if watch:
                watch.stop_if_over()
    except ApplicationEndedError as over:
        return _record(desk, job_id, over.ending)
    except (BrowserError, Error, ValueError) as error:
        say(browser_problem(error) if isinstance(error, Error) else error)
        is_sent = _is_yes(_ask_if_sent(context, name, watch))
        if watch and watch.ending:
            return _record(desk, job_id, watch.ending)
    if is_unwanted:
        return _turn_down(desk, job_id)
    if is_sent:
        _mark_applied(desk, job_id, "Marked as applied.")
    else:
        say(f"Not marked as applied. To continue later: job-copilot --apply {link}")
    return Outcome.HANDLED


def _login_keeping_report(context: BrowserContext, vault: SessionVault) -> Ask:
    """Like `show_report`, but keeps a login the user just did at an employer for the next time."""

    def report(page: Page, shown: Report) -> None:
        show_report(page, shown)
        if shown.state is RunState.PAUSED_LOGIN and find_problem(current_page(context)) is None:
            _keep_login(context, vault)

    return report


def _keep_login(context: BrowserContext, vault: SessionVault) -> None:
    page = current_page(context)
    if identify_site(page.url) in ATS_DOMAINS:
        try:
            vault.save(session_key(page.url), dict(context.storage_state()))
        except (OSError, VaultError) as error:
            say(f"Your login could not be saved. {error}")


def _offer_profile_resume(desk: Desk, context: BrowserContext, pdf: Path, name: str) -> None:
    """Recruiters see the resume in the profile, so the user decides, once for all if they like."""
    if not desk.config.replace_naukri_resume:
        question = (
            "\nNaukri sends the resume in your profile. Replace it with the one for this job?\n"
            "Recruiters will see it in your profile until you change it. Choose always if you want "
            "this\nfor every job on Naukri. You can turn it off again in the settings."
        )
        answer = ask_user(current_page(context), question, ("yes", "always", "no")).casefold()
        if answer == "always":
            desk.config.replace_naukri_resume = True
            path = desk.data_dir / "config.json"
            saved = load_settings(path, Config)
            save_settings(path, saved.model_copy(update={"replace_naukri_resume": True}))
        elif not _is_yes(answer):
            return
    if shown := replace_profile_resume(context, pdf, name):
        say(f"Your Naukri profile now shows {shown}, uploaded today.")
    else:
        message = f"The upload was not found. Add it in the browser window yourself: {pdf}"
        ask_user(current_page(context), message)
    current_page(context).close()


def _prepare_email(
    data_dir: Path, contact: Contact, to: str, title: str, body: str, pdf: Path
) -> None:
    """Put the finished email where the user can check and send it. Never sends."""
    attachment = upload_file(pdf, contact.name)
    email = build_email(
        sender=contact.email,
        name=contact.name,
        to=to,
        subject=f"Application for {title} - {contact.name}",
        body=body,
        resume=attachment["buffer"],
        file_name=attachment["name"],
    )
    say(f"\nTo: {email['To']}\nSubject: {email['Subject']}\n\n{body}")
    account = None
    try:
        if account := load_gmail_account(data_dir, contact.email):
            save_gmail_draft(account, email)
            say("The email is in your Gmail drafts, with the resume attached. Check and send it.")
            webbrowser.open(GMAIL_DRAFTS)
            return
    except EmailError as error:
        say(error)
    path = save_email_file(data_dir / "emails", email)
    say(f"The email is saved in {path}\nThe resume to attach is {pdf}")
    if not account:
        say("To get it in your Gmail drafts, run: job-copilot --gmail")


def _already_handled(store: JobStore, job_id: int, *, from_list: bool) -> bool:
    status = store.get(job_id)["status"]
    if status == JobStatus.AWAITING_REVIEW:
        if from_list:  # found on another site
            say("You opened this application earlier. It is under To confirm.")
            return True
        say("You opened this application earlier, and it was not seen to be sent. It goes on.")
    if status == JobStatus.SKIPPED_BY_USER and from_list:
        say("You skipped this job earlier.")  # found on another site
        return True
    if status == JobStatus.APPLIED:
        say("You already applied to this job.")
    return bool(status == JobStatus.APPLIED)


_ENDED = "ended"  # the answer when nobody had to give one
_UNKNOWN = "unknown"
_UNWANTED = "unwanted"
_IF_SENT = (*YES_NO, _UNWANTED)
_SUBMITTED = (
    "\nCheck every answer in the browser window, fill in what is left and submit it yourself.\n"
    "JobCopilot notices when it was sent, or when the job is closed, and goes on by itself.\n"
    "You only have to answer if nothing happens here. Did you submit this application?"
)
_NOT_SEEN = (
    "JobCopilot could not see whether this was sent. It stays under To confirm, and is marked as"
    " applied\nonce the company confirms it by email."
)


def _notice(watch: Watch, is_done: Callable[[], bool]) -> Callable[[], str | None]:
    return lambda: _ENDED if watch.look() or is_done() else None


def _pressed_apply(context: BrowserContext) -> Callable[[], bool]:
    """Notices that the user pressed Apply: another tab, another site or a form in a pop-up."""
    tabs, site = len(context.pages), identify_site(current_page(context).url)

    def in_popup() -> set[str]:
        return {f.question for f in read_form(current_page(context)) if f.in_popup}

    before = in_popup()

    def look() -> bool:
        with contextlib.suppress(Error, ValueError):  # between two pages
            if len(context.pages) > tabs:
                return current_page(context).url.startswith("https:")
            return identify_site(current_page(context).url) != site or bool(in_popup() - before)
        return False

    return look


def _is_known(url: str, company: str) -> bool:
    """Whether an address in an advert belongs to an application system or the company itself."""
    try:
        return identify_site(url) in ATS_DOMAINS or is_company_page(url, company)
    except ValueError:
        return False


def _yes(context: BrowserContext, question: str) -> bool:
    page = context.pages[-1] if context.pages else None
    try:
        return _is_yes(ask_user(page, question, YES_NO))
    except (BrowserError, Error):
        # The window was closed while waiting. The answer still matters.
        return _is_yes(ask_user(None, question, YES_NO))


def _is_yes(answer: str) -> bool:
    return answer.casefold() in ("yes", "y")


def _ask_if_sent(
    context: BrowserContext,
    name: str,
    watch: Watch | None,
    typed: Typed | None = None,
    shown: Report | None = None,
) -> str:
    """Whether the user has sent the application. The question answers itself once that shows.

    The answer is `GO_ON` if it was not the last step, and the user went to the next one.
    """

    def notice() -> str | None:
        if typed:
            typed.look()
        if watch and watch.look():
            return _ENDED
        return GO_ON if shown and shown.is_done() else None

    page = context.pages[-1] if context.pages else None
    if page:
        with contextlib.suppress(BrowserError, Error):  # closed while waiting
            return ask_user(
                page,
                _SUBMITTED,
                _IF_SENT,
                notice,
                kind=Kind.APPLICATION,
                job=name,
                fields=open_fields([(page, "")]) if typed else None,
            )

    deadline = time.monotonic() + CLOSED_WAIT_SECONDS

    def notice_later() -> str | None:
        """Only an email can tell it now, and nobody may be there to answer."""
        if watch and watch.look():
            return _ENDED
        return _UNKNOWN if time.monotonic() > deadline else None

    answer = ask_user(None, _SUBMITTED, _IF_SENT, notice_later, kind=Kind.APPLICATION, job=name)
    if answer == _UNKNOWN:
        say(_NOT_SEEN)
    return answer
