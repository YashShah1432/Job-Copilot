"""What each command-line option does. Every function returns the exit code."""

import re
import sys
import webbrowser
from contextlib import closing
from datetime import datetime
from getpass import getpass
from pathlib import Path

import httpx2

from job_copilot.ai.client import AiClient, AiError, load_ai_settings
from job_copilot.ai.job_reader import JobReader
from job_copilot.ai.resume_tailor import MAX_PROJECTS, shows_city, tailor
from job_copilot.ai.skill_linker import SkillLinker, SkillMatcher
from job_copilot.compiler.latex import LatexError, build_one_page_pdf
from job_copilot.console import say
from job_copilot.core.application_email import (
    EmailError,
    GmailAccount,
    check_gmail,
    clean_app_password,
    save_app_password,
)
from job_copilot.core.budget import AiBudget, DailyBudgetReachedError
from job_copilot.core.database import DATABASE_NAME, open_database
from job_copilot.core.filters import Listing, missing_skills
from job_copilot.core.health import run_health_checks
from job_copilot.core.jobs import JobStore
from job_copilot.core.legacy_import import import_ledger
from job_copilot.core.paths import get_user_data_dir
from job_copilot.core.requirements import Requirements
from job_copilot.core.resume import Resume, load_resume
from job_copilot.core.resume_versions import load_versions
from job_copilot.core.settings import Config, Profile, load_settings, save_settings
from job_copilot.core.skills import for_resume, load_profile
from job_copilot.core.vault import VaultError
from job_copilot.core.verifier import assess

GMAIL_SETUP_PAGE = "https://myaccount.google.com/apppasswords"


def print_health() -> int:
    report = run_health_checks()
    print(f"JobCopilot {report.version}: {report.status}")
    print(f"Data folder: {get_user_data_dir()}")
    for check in report.checks:
        label = "ok" if check.ok else "FAIL" if check.required else "warn"
        print(f"  [{label:<4}] {check.name}: {check.detail}")
    return 0 if report.status == "ok" else 1


def initialise() -> int:
    """Create what is missing in the data folder. Existing files are never changed."""
    data_dir = get_user_data_dir()
    data_dir.mkdir(parents=True, exist_ok=True)
    for name, defaults in (("config.json", Config()), ("profile.json", Profile())):
        if not (data_dir / name).exists():
            save_settings(data_dir / name, defaults)
            print(f"Created {data_dir / name}")

    with closing(open_database(data_dir / DATABASE_NAME)) as conn:
        result = import_ledger(conn, data_dir / "applications.json")
    print(f"Database ready: {data_dir / DATABASE_NAME}")
    print(
        f"Previous applications: {result.imported} imported, "
        f"{result.already_known} already known, {result.unreadable} unreadable"
    )
    return 0


def print_status() -> int:
    data_dir = get_user_data_dir()
    database = data_dir / DATABASE_NAME
    if not database.exists():
        print("No database yet. Run: job-copilot --init")
        return 1

    config = load_settings(data_dir / "config.json", Config)
    with closing(open_database(database)) as conn:
        counts = JobStore(conn).count_by_status()
        spent = AiBudget(conn, config.daily_ai_budget_usd).spent_today()
    for status, total in counts.items():
        print(f"{status}: {total}")
    limit = config.daily_ai_budget_usd
    reached = "  DAILY LIMIT REACHED, resets at midnight" if spent >= limit else ""
    print(f"AI spend today: ${spent:.4f} of ${limit:.2f}{reached}")
    return 0


def print_requirements(needs: Requirements) -> None:
    say("Read from the job description:")
    skills = ", ".join(" or ".join(group.any_of) for group in needs.required_skills)
    say(f"  required skills: {skills or 'not stated'}")
    for name in ("experience", "education", "workplace", "authorisation", "notice"):
        found = getattr(needs, name).quote
        if name == "workplace" and not found:
            found = ", ".join(needs.workplace.locations)
        say(f"  {name}: {found or 'not stated'}")


def write_resume_pdf(resume: Resume, *labels: str, show_city: bool = True) -> Path:
    """Save a one-page PDF under a new name. It is marked DRAFT until every point is confirmed."""
    result = build_one_page_pdf(resume, show_city=show_city)
    parts = [re.sub(r"\W+", "-", label).strip("-")[:40] for label in labels]
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    draft = ["DRAFT"] if resume.unconfirmed else []
    name = "_".join([*draft, "Resume", *filter(None, parts), stamp]) + ".pdf"
    folder = get_user_data_dir() / "tailored_resumes"
    folder.mkdir(exist_ok=True)
    (folder / name).write_bytes(result.pdf)

    say(f"One-page resume: {folder / name}")
    for text in result.removed:
        say(f"  left out to fit: {text}")
    for job in resume.unconfirmed:
        say(f"  DRAFT: confirm the points for {job.company} before sending this resume")
    return folder / name


def save_gmail_login(data_dir: Path, address: str, typed: str) -> None:
    """Test an app password and save it in encrypted form. Raises EmailError if it is wrong."""
    password = clean_app_password(typed)
    if not re.fullmatch(r"[A-Za-z]{16}", password):
        raise EmailError("An app password has exactly 16 letters. Nothing was saved.")
    check_gmail(GmailAccount(address, password))
    save_app_password(data_dir, password)


def connect_gmail() -> int:
    """Ask for a Gmail app password, test it and save it in encrypted form."""
    data_dir = get_user_data_dir()
    try:
        address = load_resume(data_dir).contact.email
        print(
            f"In the page that opens, log in as {address} and create an app password named "
            "JobCopilot.\nGoogle shows 16 letters. If the page is not available, turn on 2-Step "
            f"Verification first.\n{GMAIL_SETUP_PAGE}"
        )
        webbrowser.open(GMAIL_SETUP_PAGE)
        typed = getpass("Paste the 16 letters here (they stay hidden), then press Enter: ")
        save_gmail_login(data_dir, address, typed)
    except (EmailError, EOFError, OSError, ValueError, VaultError) as error:
        print(error)
        return 1
    print(
        "Gmail works. Emails will appear in your drafts, and you always send them.\n"
        "To look for answers from companies, run: job-copilot --replies"
    )
    return 0


def make_general_resume() -> int:
    try:
        resume = load_resume(get_user_data_dir())
        projects = resume.projects[:MAX_PROJECTS]
        write_resume_pdf(resume.model_copy(update={"projects": projects}), "General")
    except (LatexError, OSError, ValueError) as error:
        print(error)
        return 1
    return 0


def check_job(source: str, listing: Listing, *, make_resume: bool = False) -> int:
    """Check one job description, without saving it. Can also tailor a resume if it passes."""
    data_dir = get_user_data_dir()
    if not (data_dir / DATABASE_NAME).exists():
        print("No database yet. Run: job-copilot --init")
        return 1

    config = load_settings(data_dir / "config.json", Config)
    with (
        closing(open_database(data_dir / DATABASE_NAME)) as conn,
        httpx2.Client(timeout=60) as http,
    ):
        budget = AiBudget(conn, config.daily_ai_budget_usd)
        profile = load_profile(data_dir, conn)
        needs = Requirements()

        def read_and_print(jd_text: str) -> Requirements:
            nonlocal needs
            needs = reader(jd_text)
            print_requirements(needs)
            return needs

        try:
            raw = sys.stdin.buffer.read() if source == "-" else Path(source).read_bytes()
            text = raw.decode("utf-8-sig", errors="replace")
            client = AiClient(load_ai_settings(data_dir), budget, http)
            reader = JobReader(client)
            verdict = assess(listing, text, config, profile, read_and_print)
            skills = SkillMatcher(conn, profile, SkillLinker(client), say)
            lacking = [group for group in needs.required_skills if missing_skills([group], profile)]
            if skills.learn(skill for group in lacking for skill in group.any_of):
                verdict = assess(listing, text, config, profile, lambda _: needs)

            print("PROCEED" if verdict.passed else f"SKIP: {verdict.reason}\n{verdict.detail}")
            for note in verdict.notes:
                print(f"  note: {note}")
            if make_resume and verdict.passed:
                base, versions = load_resume(data_dir), load_versions(data_dir)
                covered = for_resume(needs.required_skills, profile)
                resume = tailor(client, base, versions, listing.title, text, covered)
                city = shows_city(resume.contact.city, needs, listing)
                write_resume_pdf(resume, listing.company, listing.title, show_city=city)
        except (AiError, DailyBudgetReachedError, LatexError, OSError, ValueError) as error:
            print(error)
            return 1
        finally:
            print(f"AI cost: ${budget.spent_here():.5f}")
    return 0
