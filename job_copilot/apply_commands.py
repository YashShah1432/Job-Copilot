"""`--apply` and `--next`: from reading a job to the point where the user submits."""

import itertools
import sqlite3
import webbrowser
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import Enum, auto
from pathlib import Path

from playwright.sync_api import BrowserContext, Error, Page, Response

from job_copilot.ai.email_writer import write_email
from job_copilot.ai.groq_client import InvalidAnswerError
from job_copilot.automation.assistant import (
    Ask,
    Report,
    RunState,
    Typed,
    email_instead_of_form,
    fill_open_form,
    find_problem,
    go_to_form,
    open_page,
)
from job_copilot.automation.browser import BrowserError, current_page, open_browser
from job_copilot.automation.form_filler import upload_file
from job_copilot.automation.form_reader import read_form
from job_copilot.automation.job_page import (
    JobPageError,
    company_page,
    is_gone,
    loaded_data,
    page_address,
    read_job,
    stays_logged_out,
)
from job_copilot.automation.naukri import replace_profile_resume
from job_copilot.automation.sent import SentCheck
from job_copilot.browser_commands import (
    GO_ON,
    browser_problem,
    describe_report,
    let_user_log_in,
    match_answers,
    show_report,
    user_passed_check,
    wants_to_log_in,
)
from job_copilot.commands import print_requirements
from job_copilot.console import YES_NO, ask_user, say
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
from job_copilot.core.resume import Contact, Resume, load_resume
from job_copilot.core.text import plural
from job_copilot.core.vault import SessionVault, VaultError, session_key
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
_GONE = "\nThis page says that the job no longer exists. Go on with it anyway?"
_OPEN_FORM = "Open the application form in the browser window."


class Outcome(Enum):
    HANDLED = auto()  # the user had the chance to submit
    SKIPPED = auto()
    STOPPED = auto()  # nothing more can or should be done now


def apply_to_job(link: str) -> int:
    def work(desk: Desk) -> Outcome:
        with browser_for(link, may_ask=True) as context:
            return _apply(desk, context, link)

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
            return 1 if work(desk) is Outcome.STOPPED else 0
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
        answer = _offer_together(desk, together)
        if answer not in ("yes", "y", "no"):
            return Outcome.STOPPED
        if answer != "no":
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


def _offer_together(desk: Desk, jobs: list[sqlite3.Row]) -> str:
    lines = [
        f"{number}. {job['title']}, {job['company']}, {job['location']} ({desk.match(job['id'])})"
        for number, job in enumerate(jobs, start=1)
    ]
    question = (
        f"\n{len(jobs)} jobs on company sites have a finished resume:\n"
        + "\n".join(lines)
        + "\nFill in all of them now, side by side? You check and submit each one yourself.\n"
        "Say no to go through them one by one."
    )
    return ask_user(None, question, ("yes", "no", "stop")).casefold()


@dataclass
class _OpenForm:
    """An application that is filled in and waits for the user in its own tab."""

    job_id: int
    name: str
    company: str
    page: Page
    typed: Typed
    sent: SentCheck


def _fill_together(desk: Desk, jobs: list[sqlite3.Row]) -> None:
    """Fill in each form in its own tab, then let the user check and submit them in any order."""
    with open_browser() as context:
        forms = [form for job in jobs if (form := _fill_in_tab(desk, context, job))]
        if forms:
            _review(desk, context, forms)


def _answer_book(desk: Desk, resume: Resume) -> AnswerBook:
    match = match_answers(desk.client)
    return AnswerBook(desk.conn, resume.contact, desk.profile, match, resume)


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
        if open_page(context, address):
            say("The site asks for a login or a check, so this one is left for later.")
            return None
        page = current_page(context)
        if not read_form(page):
            gone = "No form was found. The job may be closed."
            say(gone)
            desk.store.set_status(job["id"], JobStatus.FAILED, detail=gone)
            return None
        # Some sites keep every answer at once, and the user may submit at any moment.
        desk.store.set_status(job["id"], JobStatus.AWAITING_REVIEW)
        book = _answer_book(desk, resume)
        fill_open_form(
            context,
            book,
            lambda _, report: reports.append(report),
            company=job["company"],
            resume=pdf,
            letter=LetterForForm(desk, job["id"]),
        )
        page = current_page(context)
    except (Error, ValueError) as error:
        say(browser_problem(error) if isinstance(error, Error) else error)
        return None
    if reports:
        describe_report(reports[-1])
    left = reports[-1].left if reports else []
    form = _OpenForm(job["id"], name, job["company"], page, Typed(page, left), SentCheck(page))
    return form


def _review(desk: Desk, context: BrowserContext, forms: list[_OpenForm]) -> None:
    """Until every form was sent, or the user is done."""
    book = AnswerBook(desk.conn, load_resume(desk.data_dir).contact, desk.profile)
    turns = itertools.count()

    def look() -> str | None:
        """One tab at a time, so that the page the user works in is never slowed down."""
        form = forms[next(turns) % len(forms)]
        form.typed.look()
        return str(form.job_id) if form.sent.is_sent() else None

    while forms:
        listed = "\n".join(f"- {form.name}" for form in forms)
        question = (
            f"\n{plural(len(forms), 'application')} filled in, each in its own tab:\n{listed}\n"
            "Check every answer, fill in what is left and submit them yourself, in any order.\n"
            "JobCopilot notices what was sent. Continue here when you are done."
        )
        try:
            forms[0].page.bring_to_front()
            noticed = ask_user(current_page(context), question, (), look)
        except (BrowserError, Error):  # the window was closed
            noticed = ""
        for form in [form for form in forms if str(form.job_id) == noticed]:
            _mark_applied(desk, form.job_id, f"Sent: {form.name}. Marked as applied.")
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


def _mark_applied(desk: Desk, job_id: int, message: str) -> None:
    desk.store.set_status(job_id, JobStatus.APPLIED)
    say(message)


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
            say(f"\n{link}\n{error}")
            if (job_id := desk.store.find(link)) is not None:
                desk.store.set_status(job_id, JobStatus.FAILED, detail=str(error))
            continue
        if outcome is Outcome.STOPPED:
            return False
        if outcome is Outcome.HANDLED:
            if not context.pages or not _yes(context, "\nContinue with the next job?"):
                return False
            if not _is_open(desk, identify_site(link)):
                break
            context.new_page()  # leave the finished application open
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
        # Everything is known already, so the user can decide before the site is visited.
        job = store.get(known)
        say(f"\n{job['title']}, {job['company'] or 'company not shown'}, {job['location']}")
        outcome = _offer(desk, context, known)
        if outcome is not None:
            return outcome

    before_visit()
    with loaded_data(context) as loaded:
        problem = open_page(context, page_address(link))
        if problem is RunState.PAUSED_BLOCKED and not user_passed_check(context):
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
    if _already_handled(context, store, job_id, from_list=from_list):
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
        description: str = job["jd_text"] if desk.is_checked(job) else page.description
        verdict = verifier.verify(job_id, description)
        if not verdict.passed or not is_agreed:
            say("PROCEED" if verdict.passed else f"SKIP: {verdict.reason}\n{verdict.detail}")
            for note in verdict.notes:
                say(f"  note: {note}")
        asks_anyway = not from_list or is_priority
        # The age limit is for choosing jobs, not for giving up an application that was begun.
        is_too_old = verdict.reason is Reason.TOO_OLD and not was_started
        if is_too_old or (not verdict.passed and not asks_anyway):
            return Outcome.SKIPPED
        if not verdict.passed and not _yes(context, "Apply anyway?"):
            return Outcome.SKIPPED
        if load_resume(desk.data_dir).unconfirmed:
            say(CONFIRM_FIRST)
            return Outcome.STOPPED
        if from_list and not is_agreed:
            outcome = _offer(desk, context, job_id)
            if outcome is not None:
                return outcome
        elif not from_list:
            print_requirements(verifier.requirements(job_id))
        resume, pdf = desk.make_resume(job_id)
    finally:
        say(f"AI cost: ${desk.budget.spent_here() - spent:.5f}")
    _apply_with(desk, context, link, job_id, resume, pdf, loaded)
    return Outcome.HANDLED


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


def _offer(desk: Desk, context: BrowserContext, job_id: int) -> Outcome | None:
    """Ask whether to apply to a checked job. Returns None if the user wants to."""
    fit = desk.match(job_id)
    say(f"Match: {fit}. {' '.join(fit.reasons)}")
    print_requirements(desk.verifier.requirements(job_id))
    question = "\nMake a resume and apply to this job?"
    if desk.prepared_resume(job_id):
        question = "\nThe resume for this job is ready. Apply to it?"
    answer = ask_user(current_page(context), question, ("yes", "no", "stop")).casefold()
    if answer == "no":
        desk.store.set_status(job_id, JobStatus.SKIPPED_BY_USER)
        return Outcome.SKIPPED
    return None if answer in ("yes", "y") else Outcome.STOPPED


def _apply_with(
    desk: Desk,
    context: BrowserContext,
    link: str,
    job_id: int,
    resume: Resume,
    pdf: Path,
    loaded: Sequence[Response],
) -> None:
    """Help with the application itself, once its resume is made.

    `loaded` is what the job's page loaded about it.
    """
    store, portal = desk.store, identify_site(link)
    job = store.get(job_id)
    title: str = job["title"]
    company: str = job["company"]
    # From here on the user may submit at any moment, so never lose track of the job.
    store.set_status(job_id, JobStatus.AWAITING_REVIEW)
    by_email = False
    is_sent: bool | None = None
    try:
        address = find_application_email(job["jd_text"])
        elsewhere = company_page(current_page(context), link, loaded)
        if portal == "naukri" and not elsewhere:
            _offer_profile_resume(context, pdf, resume.contact.name)
        question = _PRESS_APPLY.get(portal, _OPEN_FORM)
        choices: tuple[str, ...] = ()
        intro, here = "The advert asks to apply on another page:", "Or use the form here: "
        if address and elsewhere:
            choices = ("email", "link", "form")
            question = (
                f"\nThis job takes applications by email, at {address}, and on this page:\n"
                f"{elsewhere}\n"
                "Choose email to have one prepared, or link to open the page and have it filled "
                "in, if you trust that address. Choose form if you opened its form yourself."
            )
        elif address:
            choices = ("email", "form")
            question = (
                f"\nThis job takes applications by email, at {address}.\n"
                f"Choose email to have it prepared, or use the form: {question}"
            )
        elif portal in PORTAL_DOMAINS:
            if elsewhere:
                name = company or "The company"
                intro = f"{name} takes applications for this job on its own page:"
                here, question = "Choose form if you opened its form yourself.", ""
            else:
                elsewhere = find_application_link(job["jd_text"], link)
        if elsewhere and not address:
            choices = ("link", "form")
            question = (
                f"\n{intro}\n{elsewhere}\n"
                "Choose link to open it and have it filled in, if you trust that address.\n"
                f"{here}{question}"
            )
        form = application_form(link)
        if form and not address:
            if form != link:
                open_page(context, form)
        else:
            check = SentCheck(current_page(context))
            answer = ask_user(current_page(context), question, choices, _sent_notice(check))
            if answer == SENT:  # some sites send it as soon as Apply is pressed
                _mark_applied(desk, job_id, "It was sent. Marked as applied.")
                return
            by_email = answer.casefold() == "email"
            if elsewhere and answer.casefold() == "link":
                open_page(context, application_form(elsewhere) or elsewhere)
                if is_gone(current_page(context)) and not _yes(context, _GONE):
                    store.set_status(job_id, JobStatus.FAILED, detail="Closed at the company.")
                    say("Left out. The job is closed at the company.")
                    return
        on_portal = identify_site(current_page(context).url) in _SENDS_PROFILE
        has_way_in = not by_email and not on_portal and go_to_form(context, title)
        no_form = not (by_email or on_portal or has_way_in)
        if no_form and (found := email_instead_of_form(context)):
            address = found
            by_email = _yes(
                context,
                f"This page has no form, but takes applications by email, at {address}.\n"
                "Prepare the email?",
            )
        if by_email and address:
            needs = desk.verifier.requirements(job_id)
            body = write_email(desk.client, resume, job["jd_text"], needs, title, company)
            _prepare_email(desk.data_dir, resume.contact, address, title, body, pdf)
        elif not on_portal:
            book = _answer_book(desk, resume)
            vault = SessionVault(desk.data_dir)
            keep_login = _login_keeping_report(context, vault)

            def report(page: Page, shown: Report) -> None:
                nonlocal is_sent
                if shown.state is not RunState.PAUSED_REVIEW:
                    keep_login(page, shown)
                    return
                describe_report(shown)
                typed = Typed(page, shown.left)
                answer = _ask(context, _SUBMITTED, typed, shown)
                typed.remember(book, company)
                shown.goes_on = answer == GO_ON
                is_sent = None if shown.goes_on else _is_yes(answer)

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
    except (BrowserError, Error, ValueError) as error:
        say(browser_problem(error) if isinstance(error, Error) else error)
    if by_email:
        is_sent = _yes(context, "\nDid you send the email?")
    elif is_sent is None:
        is_sent = _yes(context, _SUBMITTED)
    if is_sent:
        _mark_applied(desk, job_id, "Marked as applied.")
    else:
        say(f"Not marked as applied. To continue later: job-copilot --apply {link}")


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


def _offer_profile_resume(context: BrowserContext, pdf: Path, full_name: str) -> None:
    question = (
        "\nNaukri sends the resume in your profile. Replace it with the one made for this job?\n"
        "Recruiters will see it in your profile until you change it."
    )
    if not _yes(context, question):
        return
    if name := replace_profile_resume(context, pdf, full_name):
        message = f"Check in the browser window that your profile now shows {name}, uploaded today."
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


def _already_handled(
    context: BrowserContext, store: JobStore, job_id: int, *, from_list: bool
) -> bool:
    status = store.get(job_id)["status"]
    if status == JobStatus.AWAITING_REVIEW and _yes(
        context, "You opened this application earlier. Did you submit it?"
    ):
        store.set_status(job_id, JobStatus.APPLIED)
        status = JobStatus.APPLIED
    if status == JobStatus.SKIPPED_BY_USER and from_list:
        say("You skipped this job earlier.")  # found on another site
        return True
    if status == JobStatus.APPLIED:
        say("You already applied to this job.")
    return bool(status == JobStatus.APPLIED)


SENT = "sent"  # the answer when nobody had to give one
_SUBMITTED = (
    "\nCheck every answer in the browser window, fill in what is left and submit it yourself.\n"
    "Did you submit this application?"
)


def _sent_notice(check: SentCheck, typed: Typed | None = None) -> Callable[[], str | None]:
    def notice() -> str | None:
        if typed:
            typed.look()
        return SENT if check.is_sent() else None

    return notice


def _yes(context: BrowserContext, question: str) -> bool:
    return _is_yes(_ask(context, question))


def _is_yes(answer: str) -> bool:
    return answer.casefold() in ("yes", "y", SENT)


def _ask(
    context: BrowserContext, question: str, typed: Typed | None = None, shown: Report | None = None
) -> str:
    """With a form's last step, the question answers itself once that was sent.

    The answer is `GO_ON` if it was not the last step, and the user went to the next one.
    """
    page: Page | None = context.pages[-1] if context.pages else None
    try:
        notice = None
        if page and typed and shown:
            is_sent = _sent_notice(SentCheck(page), typed)

            def notice() -> str | None:
                return is_sent() or (GO_ON if shown.is_done() else None)

        return ask_user(page, question, YES_NO, notice)
    except (BrowserError, Error):
        # The window was closed while waiting. The answer still matters.
        return ask_user(None, question, YES_NO)
