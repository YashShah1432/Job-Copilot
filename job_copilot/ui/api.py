"""What the dashboard can read and do. Every route needs the login checked in `server.py`."""

import contextlib
import sqlite3
import threading
from collections.abc import Callable, Iterator
from contextlib import closing
from dataclasses import asdict
from datetime import UTC, datetime
from datetime import time as clock
from pathlib import Path
from typing import Annotated, Any, Literal

import httpx2
import segno
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, SecretStr

from job_copilot.ai.client import (
    AiError,
    forget_api_key,
    key_file,
    load_ai_settings,
    save_api_key,
    saved_keys,
)
from job_copilot.ai.providers import PROVIDERS
from job_copilot.ai.resume_tailor import MAX_PROJECTS
from job_copilot.apply_commands import apply_to_job, apply_to_next
from job_copilot.browser_commands import log_in, practise
from job_copilot.commands import initialise, save_gmail_login
from job_copilot.compiler.latex import LatexError, build_one_page_pdf
from job_copilot.core.ai_models import (
    MODELS,
    AiModel,
    AiTask,
    candidates,
    load_choices,
    save_choice,
)
from job_copilot.core.answers import (
    change_answer,
    facts_known,
    forget_answer,
    forget_corrections,
    saved_answers,
)
from job_copilot.core.application_email import EmailError, load_gmail_account
from job_copilot.core.background import (
    load_background,
    save_background,
    start_with_windows,
    starts_with_windows,
)
from job_copilot.core.budget import AiBudget, DailyBudgetReachedError, month_costs
from job_copilot.core.company_boards import SUGGESTIONS, BoardError, FoundBoard, find_boards
from job_copilot.core.database import DATABASE_NAME, open_database, transaction
from job_copilot.core.documents import (
    CoverLetter,
    delete_document,
    load_document,
    save_document,
)
from job_copilot.core.filters import Verdict, is_other_type
from job_copilot.core.health import code_state
from job_copilot.core.insights import insights
from job_copilot.core.job_list import VIEWS, export_csv, job_details, list_jobs
from job_copilot.core.job_types import JobType
from job_copilot.core.job_url import PORTAL_DOMAINS, SET_ASIDE, identify_site
from job_copilot.core.jobs import JobStatus, JobStore
from job_copilot.core.match_score import Match, best_first, match, needs_in_short
from job_copilot.core.paths import get_user_data_dir
from job_copilot.core.phone_lock import LockError
from job_copilot.core.phones import CODE_SECONDS, PairingError, PhoneBook
from job_copilot.core.places import indian_cities
from job_copilot.core.replies import ReplyKind, ReplyStore
from job_copilot.core.requirements import Requirements
from job_copilot.core.resume import BASE_RESUME, Resume, load_resume, save_resume
from job_copilot.core.resume_versions import (
    Versions,
    follow_changes,
    load_versions,
    save_versions,
)
from job_copilot.core.roles import all_roles, suggest_roles
from job_copilot.core.run_lock import BusyError
from job_copilot.core.schedule import ScheduleError, schedule, scheduled_time, unschedule
from job_copilot.core.settings import Config, Profile, filter_hash, load_settings, save_settings
from job_copilot.core.site_login import (
    SiteAccounts,
    SiteLogin,
    forget_site_login,
    load_site_login,
    save_site_login,
)
from job_copilot.core.skills import SkillLinks, load_profile
from job_copilot.core.tailscale import (
    DOWNLOAD,
    ConsentNeededError,
    TailscaleError,
    close_way,
    look,
    open_way,
)
from job_copilot.core.vault import SessionVault, VaultError
from job_copilot.core.verifier import JobVerifier, saved_verdict
from job_copilot.core.web_push import PushError
from job_copilot.daily_commands import RESULT_NAME, last_result
from job_copilot.document_commands import save_letter_pdf, write_letter, write_sheet
from job_copilot.prepare_commands import (
    check_jobs,
    find_and_check,
    find_prepared_resume,
    is_checked,
    open_desk,
    prepare_jobs,
)
from job_copilot.reply_commands import check_replies, write_follow_up
from job_copilot.search_commands import oldest_allowed
from job_copilot.ui.runs import AlreadyRunningError, Runner


def _stay_on_laptop(request: Request) -> None:
    if request.state.from_phone:
        raise HTTPException(403, "For safety, this can only be done on the laptop.")


router = APIRouter(prefix="/api")
# For secrets, for who gets in, and for what would end the program that the phone talks to.
laptop_router = APIRouter(prefix="/api", dependencies=[Depends(_stay_on_laptop)])


class Start(BaseModel):
    task: Literal["search", "check", "prepare", "replies", "next", "apply", "login", "practice"]
    target: str = ""


class Answer(BaseModel):
    question: int
    answer: str = ""


class TypedFields(BaseModel):
    question: int
    answers: dict[int, Annotated[str, Field(max_length=10_000)]]


class Decision(BaseModel):
    decision: Literal["applied", "skip", "retry", "undo"]


class Standing(BaseModel):
    kind: ReplyKind


class Reminder(BaseModel):
    decision: Literal["draft", "dismiss"]


class ChangedLetter(BaseModel):
    text: str = Field(min_length=1, max_length=6000)


class Points(BaseModel):
    company: str
    bullets: list[str] = Field(min_length=1)
    confirmed: bool


class CheckedVersions(BaseModel):
    versions: Versions
    confirmed: bool


class RefusedSkill(BaseModel):
    wanted: str = Field(min_length=1, max_length=100)


class AnswerText(BaseModel):
    answer: str = Field(min_length=1)


class Company(BaseModel):
    text: str = Field(min_length=2, max_length=300)


class ChosenRoles(BaseModel):
    chosen: list[str]


class ChosenTypes(BaseModel):
    types: list[JobType]


class ChosenLook(BaseModel):
    look: Literal["night", "day"]


class DailyTime(BaseModel):
    time: clock | None


class ChosenBackground(BaseModel):
    stays: bool
    keeps_awake: bool
    starts_with_windows: bool


class WantedWay(BaseModel):
    open: bool


class AiKey(BaseModel):
    key: SecretStr


class ModelChoice(BaseModel):
    task: AiTask
    model: str | None = None  # none means the automatic choice


class GmailPassword(BaseModel):
    password: SecretStr


class ChangedLogin(BaseModel):
    email: str = Field(max_length=200)
    # None keeps the one that is saved.
    password: SecretStr | None = None
    creates_accounts: bool
    asks_first: bool


_DECISIONS = {
    "applied": JobStatus.APPLIED,
    "skip": JobStatus.SKIPPED_BY_USER,
    "retry": JobStatus.DISCOVERED,
}


@contextlib.contextmanager
def _database() -> Iterator[sqlite3.Connection]:
    path = get_user_data_dir() / DATABASE_NAME
    if not path.exists():
        initialise()
    with closing(open_database(path)) as conn:
        yield conn


def _config() -> Config:
    return load_settings(get_user_data_dir() / "config.json", Config)


def _profile() -> Profile:
    data_dir = get_user_data_dir()
    if not (data_dir / DATABASE_NAME).exists():
        return load_settings(data_dir / "profile.json", Profile)
    with closing(open_database(data_dir / DATABASE_NAME)) as conn:
        return load_profile(data_dir, conn)


def _resume() -> Resume | None:
    data_dir = get_user_data_dir()
    return load_resume(data_dir) if (data_dir / BASE_RESUME).exists() else None


def judge_again() -> None:
    """Let known jobs follow changed settings or rules at once. Free, and reads nothing again."""

    def read_nothing(_: str) -> Requirements:
        raise RuntimeError("Only jobs that were read before are judged again.")

    path = get_user_data_dir() / DATABASE_NAME
    if path.exists():
        with closing(open_database(path)) as conn:
            JobVerifier(conn, _config(), _profile(), read_nothing).check_again()


def _follow_facts(resume: Resume, profile: Profile, now: Resume, new: Profile) -> None:
    """What the user says here is newer than what they typed into a form before."""
    before = facts_known(resume.contact, profile, resume)
    after = facts_known(now.contact, new, now)
    if before != after:
        with _database() as conn, transaction(conn):
            forget_corrections(conn, before, after)


def _phones(request: Request) -> PhoneBook:
    phones: PhoneBook = request.app.state.phones
    return phones


def _count_changes(request: Request) -> int:
    """The daily search is a program of its own, so its report tells that something is new."""
    state = request.app.state
    try:
        report = (get_user_data_dir() / RESULT_NAME).stat().st_mtime_ns
    except OSError:
        report = 0
    if report != state.daily_report:
        state.changes += state.daily_report is not None
        state.daily_report = report
    changes: int = state.changes
    return changes


def _runner(request: Request) -> Runner:
    runner: Runner = request.app.state.runner
    return runner


@router.get("/overview")
def overview() -> dict[str, Any]:
    data_dir, config, resume = get_user_data_dir(), _config(), _resume()
    vault = SessionVault(data_dir)
    with _database() as conn:
        store = JobStore(conn, config.repost_window_days)
        waiting, unchecked = _waiting(conn, config)
        return {
            "name": resume.contact.name if resume else "",
            "email": resume.contact.email if resume else "",
            "has_resume": resume is not None,
            "unconfirmed": [job.company for job in resume.unconfirmed] if resume else [],
            "new_versions": len(load_versions(data_dir).unconfirmed),
            "has_titles": bool(config.job_titles),
            "job_types": [{"name": t, "chosen": t in config.job_types} for t in JobType],
            "ai_ready": _works(lambda: load_ai_settings(data_dir)),
            "gmail": _works(lambda: load_gmail_account(data_dir, "")),
            "counts": store.count_by_status(),
            "waiting": len(waiting),
            "unchecked": len(unchecked),
            "prepared": sum(
                find_prepared_resume(conn, data_dir, job_id) is not None for job_id in waiting
            ),
            "ai_spent": float(AiBudget(conn, config.daily_ai_budget_usd).spent_today()),
            "ai_limit": float(config.daily_ai_budget_usd),
            "portals": [
                {
                    "key": portal,
                    "enabled": portal in config.enabled_portals,
                    "logged_in": vault.has(portal),
                    "started_today": len(store.started_today(portal)),
                    "daily_limit": config.applications_per_day(portal),
                }
                for portal in PORTAL_DOMAINS
                if portal not in SET_ASIDE
            ],
        }


def _waiting(
    conn: sqlite3.Connection, config: Config
) -> tuple[dict[int, sqlite3.Row], dict[int, sqlite3.Row]]:
    """The jobs whose description was read and suits the user, and those not read yet."""
    current_hash = filter_hash(config, _profile())
    rows = JobStore(conn).waiting(current_hash, oldest_allowed(config))
    rows = [row for row in rows if not is_other_type(row, config)]
    checked = {row["id"]: row for row in rows if is_checked(row, current_hash)}
    return checked, {row["id"]: row for row in rows if row["id"] not in checked}


def _doubts(conn: sqlite3.Connection, config: Config) -> dict[int, Verdict]:
    """The started applications to jobs that do not suit the user, and why not."""
    config = _for_started(config)
    query = "SELECT * FROM jobs WHERE status = ?"
    rows = conn.execute(query, (JobStatus.AWAITING_REVIEW,)).fetchall()
    verdicts = {row["id"]: saved_verdict(row, config, _profile()) for row in rows}
    return {job_id: verdict for job_id, verdict in verdicts.items() if not verdict.passed}


def _for_started(config: Config) -> Config:
    """The kinds of jobs are chosen for the next search, so they say nothing of a started one."""
    return config.model_copy(update={"job_types": []})


def _with_match(details: dict[str, Any], found: Match) -> dict[str, Any]:
    return details | {
        "match": {"percent": found.percent, "estimate": found.is_estimate, "why": found.reasons}
    }


def _works(load: Callable[[], object]) -> bool:
    try:
        return load() is not None
    except (AiError, EmailError, ValueError):
        return False


@router.get("/update")
def update(request: Request) -> dict[str, bool]:
    """Whether the program was updated after this copy of it was started."""
    return {"outdated": code_state() != request.app.state.code}


@laptop_router.post("/restart")
def restart(request: Request) -> dict[str, bool]:
    if _runner(request).snapshot()["state"] != "IDLE":
        raise HTTPException(409, "JobCopilot is still working. Stop that first, then restart.")
    request.app.state.restart()
    return {"restarting": True}


@router.get("/run")
def run_state(request: Request, after: int = 0) -> dict[str, Any]:
    """`changes` counts what was saved, so that laptop and phone notice each other's changes."""
    if request.state.from_phone:
        _runner(request).phone_is_open()
    return _runner(request).snapshot(after) | {"changes": _count_changes(request)}


@router.post("/run")
def start_run(request: Request, start: Start) -> dict[str, Any]:
    target = start.target.strip()
    if start.task == "apply":
        identify_site(target)  # raises ValueError if it is not a web address
    if start.task == "login" and target not in PORTAL_DOMAINS:
        raise HTTPException(422, "Unknown site.")
    tasks: dict[str, Callable[[], int]] = {
        "search": find_and_check,
        "check": check_jobs,
        "prepare": prepare_jobs,
        "replies": check_replies,
        "next": apply_to_next,
        "apply": lambda: apply_to_job(target),
        "login": lambda: log_in(target),
        "practice": lambda: practise(None),
    }
    try:
        _runner(request).start(start.task, tasks[start.task])
    except AlreadyRunningError as error:
        raise HTTPException(409, "Something is already running. Stop it first.") from error
    except BusyError as error:
        raise HTTPException(409, str(error)) from error
    return _runner(request).snapshot()


@router.post("/run/answer")
def answer_question(request: Request, answer: Answer) -> dict[str, Any]:
    if not _runner(request).answer(answer.question, answer.answer):
        raise HTTPException(409, "That question is no longer open.")
    return _runner(request).snapshot()


@router.post("/run/fields")
def fill_fields(request: Request, typed: TypedFields) -> dict[str, Any]:
    """Answers for the form in the laptop's browser. They are typed in there, never sent."""
    if not _runner(request).fill(typed.question, typed.answers):
        raise HTTPException(409, "That question is no longer open.")
    return _runner(request).snapshot()


@router.post("/run/stop")
def stop_run(request: Request) -> dict[str, Any]:
    _runner(request).stop()
    return _runner(request).snapshot()


@router.get("/jobs")
def jobs(
    view: Literal["waiting", "unchecked", "review", "applied", "skipped", "failed", "all"] = "all",
    q: str = "",
    page: int = Query(default=1, ge=1),
) -> dict[str, Any]:
    with _database() as conn:
        config = _config()
        if view == "review":
            doubts = _doubts(conn, config)
            listed = list_jobs(conn, VIEWS[view], q, page)
            for job in listed["jobs"]:
                job["doubt"] = doubts[job["id"]].detail if job["id"] in doubts else None
            return listed | {"doubts": len(doubts)}
        if view not in ("waiting", "unchecked"):
            return list_jobs(conn, VIEWS[view], q, page)
        checked, unchecked = _waiting(conn, config)
        rows = (checked if view == "waiting" else unchecked).values()
        rated = {row["id"]: found for row, found in best_first(rows, config, _profile())}
        found = list_jobs(conn, VIEWS["all"], q, page, only=list(rated))
        needs = {row["id"]: needs_in_short(row, _profile()) for row in rows}
        found["jobs"] = [
            _with_match(job, rated[job["id"]]) | {"needs": needs[job["id"]]}
            for job in found["jobs"]
        ]
        return found


@router.post("/jobs/unsuitable")
def skip_unsuitable() -> dict[str, int]:
    """Give up the started applications to jobs that do not suit the user."""
    with _database() as conn:
        config, store = _config(), JobStore(conn)
        current_hash = filter_hash(config, _profile())
        doubts = _doubts(conn, config)
        for job_id, verdict in doubts.items():
            store.set_status(
                job_id,
                JobStatus.SKIPPED_FILTER,
                reason_code=verdict.reason,
                detail=verdict.detail,
                filter_hash=current_hash,
            )
        return {"moved": len(doubts)}


@router.get("/jobs/export")
def export_jobs() -> Response:
    with _database() as conn:
        text = export_csv(conn)
    headers = {"Content-Disposition": 'attachment; filename="jobs.csv"'}
    # The mark at the start makes Excel read it as UTF-8.
    return Response("\ufeff" + text, media_type="text/csv; charset=utf-8", headers=headers)


@router.get("/jobs/{job_id}")
def job(job_id: int) -> dict[str, Any]:
    with _database() as conn:
        details = job_details(conn, job_id)
        row = JobStore(conn).get(job_id)
        if row["status"] == JobStatus.AWAITING_REVIEW:
            details["doubt"] = (
                saved_verdict(row, _for_started(_config()), _profile()).detail or None
            )
        return _with_match(details, match(row, _config(), _profile()))


@router.post("/jobs/{job_id}/decision")
def decide(job_id: int, decision: Decision) -> dict[str, Any]:
    with _database() as conn:
        store = JobStore(conn)
        if decision.decision == "undo":
            store.undo_applied(job_id)
        else:
            store.set_status(job_id, _DECISIONS[decision.decision], detail="your decision")
        return job_details(conn, job_id)


@router.get("/insights")
def read_insights() -> dict[str, Any]:
    """Missing skills, and which sites and kinds of jobs lead to answers."""
    with _database() as conn:
        return asdict(insights(conn, _config(), _profile()))


@router.get("/costs")
def read_costs(
    month: str | None = Query(default=None, pattern=r"^20\d\d-(0[1-9]|1[0-2])$"),
) -> dict[str, Any]:
    """What the AI cost in a month, by day and by model."""
    with _database() as conn:
        limit = float(_config().daily_ai_budget_usd)
        return asdict(month_costs(conn, month)) | {"daily_limit": limit}


@router.get("/replies")
def replies() -> dict[str, Any]:
    """The last answers, and the applications that nobody answered for a while."""
    with _database() as conn:
        store = ReplyStore(conn)
        silent = store.to_follow_up(_config().follow_up_days, datetime.now(UTC))
        return {
            "latest": store.latest(),
            "silent": [
                {
                    "job_id": application.job_id,
                    "company": application.company,
                    "title": application.title,
                    "applied_at": application.applied_at.isoformat(),
                }
                for application in silent
            ],
        }


@router.post("/jobs/{job_id}/standing")
def set_standing(job_id: int, standing: Standing) -> dict[str, Any]:
    """What the user heard from the company in another way, such as by phone."""
    with _database() as conn:
        ReplyStore(conn).set_by_user(job_id, standing.kind)
        return job_details(conn, job_id)


@router.delete("/replies/{reply_id}")
def detach_reply(reply_id: int) -> dict[str, Any]:
    """An email that is not about this job."""
    with _database() as conn:
        ReplyStore(conn).detach(reply_id)
    return replies()


@router.post("/jobs/{job_id}/reminder")
def remind(job_id: int, reminder: Reminder) -> dict[str, Any]:
    """Write an email that asks for news, for the user to send, or do not mention it again."""
    with _database() as conn:
        if reminder.decision == "dismiss":
            ReplyStore(conn).close_follow_up(job_id, drafted=False)
            return {"in_gmail": False, "path": "", "to": ""}
        return asdict(write_follow_up(conn, get_user_data_dir(), job_id))


@router.post("/jobs/{job_id}/letter")
def make_letter(job_id: int) -> dict[str, Any]:
    """Write a cover letter for this job, unless there is one."""
    with open_desk() as desk:
        write_letter(desk, job_id)
        return job_details(desk.conn, job_id)


@router.put("/jobs/{job_id}/letter")
def change_letter(job_id: int, letter: ChangedLetter) -> dict[str, Any]:
    with _database() as conn:
        JobStore(conn).get(job_id)
        save_document(conn, job_id, CoverLetter(text=letter.text.strip() + "\n"))
        return job_details(conn, job_id)


@router.delete("/jobs/{job_id}/letter")
def forget_letter(job_id: int) -> dict[str, Any]:
    with _database() as conn:
        delete_document(conn, job_id, CoverLetter)
        return job_details(conn, job_id)


@router.get("/jobs/{job_id}/letter.pdf")
def letter_pdf(job_id: int) -> FileResponse:
    data_dir = get_user_data_dir()
    with _database() as conn:
        letter = load_document(conn, job_id, CoverLetter)
    if letter is None:
        raise HTTPException(404, "There is no cover letter for this job.")
    path = save_letter_pdf(data_dir, job_id, letter.text)
    return FileResponse(path, media_type="application/pdf")


@router.post("/jobs/{job_id}/interview")
def make_interview_sheet(job_id: int) -> dict[str, Any]:
    with open_desk() as desk:
        write_sheet(desk, job_id)
        return job_details(desk.conn, job_id)


@router.get("/resumes/{resume_id}.pdf")
def tailored_resume(resume_id: int) -> FileResponse:
    with _database() as conn:
        row = conn.execute(
            "SELECT pdf_path FROM tailored_resumes WHERE id = ?", (resume_id,)
        ).fetchone()
    folder = (get_user_data_dir() / "tailored_resumes").resolve()
    path = Path(row["pdf_path"]).resolve() if row else None
    if path is None or not path.is_relative_to(folder) or not path.is_file():
        raise HTTPException(404, "That resume no longer exists.")
    return FileResponse(path, media_type="application/pdf")


@router.get("/config")
def read_config() -> Config:
    return _config()


@router.put("/config")
def write_config(config: Config) -> Config:
    config.job_types_chosen = True  # the page shows them, so saving it confirms them
    save_settings(get_user_data_dir() / "config.json", config)
    judge_again()
    return config


@router.get("/suggestions")
def suggestions() -> dict[str, Any]:
    """Cities in India and job titles to choose from while typing."""
    return {"cities": indian_cities(), "roles": all_roles()}


@router.post("/suggestions/roles")
def similar_roles(roles: ChosenRoles) -> list[str]:
    """Titles close to the chosen ones that would find further jobs. Nothing is saved."""
    return suggest_roles(roles.chosen, _profile().skills)


@router.put("/job-types")
def choose_job_types(chosen: ChosenTypes) -> dict[str, Any]:
    """Look only for these kinds of jobs from now on, or for every kind if there is none."""
    config = _config()
    config.job_types = [kind for kind in JobType if kind in chosen.types]
    write_config(config)
    return overview()


@router.put("/look")
def choose_look(chosen: ChosenLook, request: Request) -> dict[str, str]:
    """Show the dashboard by night or by day from now on."""
    config = _config()
    config.look = chosen.look
    save_settings(get_user_data_dir() / "config.json", config)
    request.app.state.paint(config.look)  # the bar of the window too
    return {"look": config.look}


@router.get("/daily")
def daily() -> dict[str, Any]:
    """When the daily search runs, and what it found last."""
    at, result = scheduled_time(), last_result(get_user_data_dir())
    return {
        "time": at.strftime("%H:%M") if at else None,
        "last": result
        and {
            "ended_at": result.ended_at,
            "title": result.title,
            "has_problems": result.has_problems,
            "lines": result.lines,
        },
    }


@router.put("/daily")
def set_daily(chosen: DailyTime) -> dict[str, Any]:
    if chosen.time is None:
        unschedule()
    else:
        schedule(chosen.time)
    return daily()


@router.get("/background")
def read_background() -> dict[str, bool]:
    """What JobCopilot does without its window."""
    background = load_background(get_user_data_dir())
    return {
        "stays": background.stays,
        "keeps_awake": background.keeps_awake,
        "starts_with_windows": starts_with_windows(),
    }


@laptop_router.put("/background")
def write_background(chosen: ChosenBackground, request: Request) -> dict[str, bool]:
    data_dir = get_user_data_dir()
    background = load_background(data_dir)
    if chosen.starts_with_windows != starts_with_windows():
        start_with_windows(chosen.starts_with_windows)
    if chosen.stays and not background.stays:
        background.was_told = False
    background.stays, background.keeps_awake = chosen.stays, chosen.keeps_awake
    save_background(data_dir, background)
    request.app.state.waker.look_again()
    return read_background()


@laptop_router.post("/end")
def end(request: Request) -> dict[str, bool]:
    """End JobCopilot for good, also if closing the window only hides it."""
    if _runner(request).snapshot()["state"] != "IDLE":
        raise HTTPException(409, "JobCopilot is still working. Stop that first, then end it.")
    threading.Timer(0.3, request.app.state.end).start()  # once this answer is sent
    return {"ending": True}


@laptop_router.get("/phones")
def read_phones(request: Request) -> dict[str, Any]:
    """Who may open the dashboard from afar, and whether the way there is open."""
    phones = _phones(request)
    way = look(request.app.state.address)
    return {
        "way": way.state if way.state != "on" or phones.host else "off",
        "download": DOWNLOAD,
        "name": way.host,
        "host": phones.host,
        "phones": [
            phone.model_dump(mode="json", include={"id", "name", "paired_at", "seen_at"})
            | {"has_lock": phone.has_lock, "is_told": phone.push is not None}
            for phone in phones.all()
        ],
    }


@laptop_router.put("/phones/way")
def change_way(wanted: WantedWay, request: Request) -> dict[str, Any]:
    """Let connected phones reach this laptop, or no longer."""
    phones, address = _phones(request), request.app.state.address
    if not wanted.open:
        phones.set_host("")  # first, since this already keeps everybody out
        close_way(address)
        return read_phones(request)
    try:
        phones.set_host(open_way(address))
    except ConsentNeededError as error:
        return read_phones(request) | {"consent": error.link}
    return read_phones(request)


@laptop_router.post("/phones/invite")
def invite_phone(request: Request) -> dict[str, Any]:
    """A picture of the link that lets in one phone. The link itself is a secret."""
    phones = _phones(request)
    if not phones.host:
        raise HTTPException(409, "Connect this laptop first.")
    # What follows the "#" never leaves the phone by itself, so it stands in no log.
    link = f"https://{phones.host}/pair#{phones.invite()}"
    picture = segno.make(link, error="m", micro=False).svg_data_uri(scale=8, border=3, light="#fff")
    return {"picture": picture, "seconds": CODE_SECONDS}


@laptop_router.delete("/phones/{phone_id}")
def remove_phone(phone_id: str, request: Request) -> dict[str, Any]:
    _phones(request).remove(phone_id)
    return read_phones(request)


@router.get("/companies")
def suggested_companies() -> list[str]:
    """Career pages that can be watched, for a start."""
    return list(SUGGESTIONS)


@router.post("/companies/find")
def find_company(company: Company) -> list[FoundBoard]:
    """The lists of openings for a name or link. Nothing is saved."""
    with httpx2.Client() as http:
        return find_boards(company.text, http)


@router.get("/profile")
def read_profile() -> Profile:
    return _profile()


@router.put("/profile")
def write_profile(profile: Profile) -> Profile:
    before = _profile()
    save_settings(get_user_data_dir() / "profile.json", profile)
    if resume := _resume():
        _follow_facts(resume, before, resume, profile)
    judge_again()
    return profile


@router.get("/resume")
def read_resume() -> Resume | None:
    return _resume()


@router.put("/resume")
def write_resume(changed: Resume) -> Resume:
    """Save everything but the points of jobs, which `write_points` saves with a confirmation."""
    data_dir = get_user_data_dir()
    saved = load_resume(data_dir)
    changed.experience = saved.experience
    save_resume(data_dir, changed)
    _follow_facts(saved, _profile(), changed, _profile())
    if len(saved.projects) == len(changed.projects):
        for before, after in zip(saved.projects, changed.projects, strict=True):
            follow_changes(data_dir, before.bullets, after.bullets)
    return changed


@router.get("/resume/versions")
def read_versions() -> dict[str, Any]:
    """The other wordings, projects and skills, and which of them the user has not checked."""
    versions = load_versions(get_user_data_dir())
    return {"versions": versions, "unconfirmed": versions.unconfirmed}


@router.put("/resume/versions")
def write_versions(checked: CheckedVersions) -> dict[str, Any]:
    data_dir = get_user_data_dir()
    # What counts as confirmed is decided here, not by the page.
    checked.versions.confirmed = load_versions(data_dir).confirmed
    save_versions(data_dir, checked.versions, confirm=checked.confirmed)
    return read_versions()


@router.get("/resume/skills")
def covered_skills() -> list[dict[str, str]]:
    """Skills of jobs that one of the user's covers, the newest first."""
    skills = _profile().skills
    with _database() as conn:
        links = SkillLinks(conn, skills).all()
    return [{"wanted": x.wanted, "held": x.held, "relation": x.relation} for x in links]


@router.post("/resume/skills/refuse")
def refuse_skill(skill: RefusedSkill) -> list[dict[str, str]]:
    with _database() as conn:
        SkillLinks(conn, []).refuse(skill.wanted)
    return covered_skills()


@router.get("/resume.pdf")
def general_resume() -> Response:
    """The base resume as one page, made on request and not saved."""
    resume = load_resume(get_user_data_dir())
    projects = resume.projects[:MAX_PROJECTS]
    result = build_one_page_pdf(resume.model_copy(update={"projects": projects}))
    return Response(result.pdf, media_type="application/pdf")


@router.put("/resume/experience/{index}")
def write_points(index: int, points: Points) -> Resume:
    """Save the points of one job as the user wrote them, and whether they are all true."""
    data_dir = get_user_data_dir()
    resume = load_resume(data_dir)
    bullets = [text for bullet in points.bullets if (text := " ".join(bullet.split()))]
    if not 0 <= index < len(resume.experience) or not bullets:
        raise HTTPException(422, "Keep at least one point.")
    entry = resume.experience[index]
    if entry.company != points.company:
        raise HTTPException(409, "The resume has changed. Reload the page.")
    before = entry.bullets
    entry.bullets, entry.confirmed = bullets, points.confirmed
    save_resume(data_dir, resume)
    follow_changes(data_dir, before, bullets)
    return resume


@router.get("/answers")
def answers() -> list[dict[str, Any]]:
    with _database() as conn:
        return saved_answers(conn)


@router.put("/answers/{answer_id}")
def write_answer(answer_id: int, answer: AnswerText) -> list[dict[str, Any]]:
    with _database() as conn, transaction(conn):
        if not change_answer(conn, answer_id, answer.answer):
            raise HTTPException(404, "That answer no longer exists.")
    return answers()


@router.delete("/answers/{answer_id}")
def delete_answer(answer_id: int) -> list[dict[str, Any]]:
    with _database() as conn:
        forget_answer(conn, answer_id)
    return answers()


@laptop_router.post("/gmail")
def connect_gmail(gmail: GmailPassword) -> dict[str, bool]:
    data_dir = get_user_data_dir()
    save_gmail_login(
        data_dir, load_resume(data_dir).contact.email, gmail.password.get_secret_value()
    )
    return {"gmail": True}


@router.get("/ai")
def read_ai() -> dict[str, Any]:
    """Which AI providers have a key, and which model does which work. Never returns a key."""
    data_dir = get_user_data_dir()
    keys, choices = saved_keys(data_dir), load_choices(data_dir)

    def told(model: AiModel, task: AiTask) -> dict[str, Any]:
        return {
            "id": model.id,
            "label": model.label,
            "cost": float(model.usual_cost(task)),
            "has_key": model.provider in keys,
        }

    return {
        "providers": [
            {
                "key": provider.key,
                "label": provider.label,
                "has_key": provider.key in keys,
                "can_forget": (data_dir / key_file(provider.key)).exists(),
                "key_start": provider.key_start,
                "key_page": provider.key_page,
                "note": provider.note,
            }
            for provider in PROVIDERS.values()
        ],
        "tasks": [
            {
                "key": task,
                "chosen": choices.get(task),
                "automatic": [told(model, task) for model in candidates(task, keys)[:1]],
                "models": [told(model, task) for model in MODELS.values()],
            }
            for task in AiTask
        ],
    }


@laptop_router.post("/ai/keys/{provider}")
def connect_ai(provider: str, typed: AiKey) -> dict[str, Any]:
    if provider not in PROVIDERS:
        raise HTTPException(404, "Unknown AI provider.")
    data_dir = get_user_data_dir()
    with _database() as conn, httpx2.Client(timeout=60) as http:
        budget = AiBudget(conn, _config().daily_ai_budget_usd)
        save_api_key(data_dir, provider, typed.key.get_secret_value(), budget, http)
        return {"cost": float(budget.spent_here())}


@laptop_router.delete("/ai/keys/{provider}")
def disconnect_ai(provider: str) -> dict[str, bool]:
    if provider not in PROVIDERS:
        raise HTTPException(404, "Unknown AI provider.")
    forget_api_key(get_user_data_dir(), provider)
    return {"has_key": False}


@router.post("/ai/models")
def choose_model(choice: ModelChoice) -> dict[str, Any]:
    save_choice(get_user_data_dir(), choice.task, choice.model)
    return read_ai()


@router.get("/site-login")
def read_site_login() -> dict[str, Any]:
    """The login for company sites, without its password, and where it was used."""
    login = load_site_login(get_user_data_dir())
    with _database() as conn:
        return {
            "saved": login is not None,
            "email": login.email if login else "",
            "creates_accounts": login is not None and login.creates_accounts,
            "asks_first": login is None or login.asks_first,
            "accounts": SiteAccounts(conn).all(),
        }


@laptop_router.put("/site-login")
def write_site_login(changed: ChangedLogin) -> dict[str, Any]:
    data_dir = get_user_data_dir()
    if changed.password is not None:
        password = changed.password.get_secret_value()
    elif saved := load_site_login(data_dir):
        password = saved.password
    else:
        password = ""
    save_site_login(
        data_dir,
        SiteLogin(changed.email.strip(), password, changed.creates_accounts, changed.asks_first),
    )
    with _database() as conn:
        SiteAccounts(conn).try_again()
    return read_site_login()


@laptop_router.delete("/site-login")
def delete_site_login() -> dict[str, Any]:
    forget_site_login(get_user_data_dir())
    return read_site_login()


# Their messages are written for the user and never contain secrets.
SHOWN_ERRORS = (
    AiError,
    BoardError,
    DailyBudgetReachedError,
    EmailError,
    LatexError,
    PairingError,
    PushError,
    LockError,
    ScheduleError,
    TailscaleError,
    VaultError,
    ValueError,
)
