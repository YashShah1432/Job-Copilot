"""Command-line entry point."""

import argparse
import io
import sys
from collections.abc import Sequence
from contextlib import closing
from pathlib import Path

import httpx2
import uvicorn

from job_copilot.ai.groq_client import AiError, GroqClient, load_ai_settings
from job_copilot.ai.job_reader import JobReader
from job_copilot.core.budget import AiBudget, DailyBudgetReachedError
from job_copilot.core.database import DATABASE_NAME, open_database
from job_copilot.core.filters import Listing
from job_copilot.core.health import run_health_checks
from job_copilot.core.jobs import JobStore
from job_copilot.core.legacy_import import import_ledger
from job_copilot.core.paths import get_user_data_dir
from job_copilot.core.requirements import Requirements
from job_copilot.core.settings import Config, Profile, load_settings, save_settings
from job_copilot.core.verifier import assess
from job_copilot.ui.server import create_app

HOST = "127.0.0.1"
PORT = 8765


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
    print("Read from the job description:")
    skills = ", ".join(" or ".join(group.any_of) for group in needs.required_skills)
    print(f"  required skills: {skills or 'not stated'}")
    for name in ("experience", "education", "workplace", "authorisation", "notice"):
        found = getattr(needs, name).quote
        if name == "workplace" and not found:
            found = ", ".join(needs.workplace.locations)
        print(f"  {name}: {found or 'not stated'}")


def verify_text(source: str, listing: Listing) -> int:
    """Check one job description against the filters and profile, without saving it."""
    data_dir = get_user_data_dir()
    if not (data_dir / DATABASE_NAME).exists():
        print("No database yet. Run: job-copilot --init")
        return 1
    # Older Windows consoles cannot show every character a JD may contain.
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(errors="replace")

    config = load_settings(data_dir / "config.json", Config)
    profile = load_settings(data_dir / "profile.json", Profile)
    with (
        closing(open_database(data_dir / DATABASE_NAME)) as conn,
        httpx2.Client(timeout=60) as http,
    ):
        budget = AiBudget(conn, config.daily_ai_budget_usd)
        try:
            raw = sys.stdin.buffer.read() if source == "-" else Path(source).read_bytes()
            reader = JobReader(GroqClient(load_ai_settings(data_dir), budget, http))
            text = raw.decode("utf-8-sig", errors="replace")

            def read_and_print(jd_text: str) -> Requirements:
                needs = reader(jd_text)
                print_requirements(needs)
                return needs

            verdict = assess(listing, text, config, profile, read_and_print)
        except (AiError, DailyBudgetReachedError, OSError, ValueError) as error:
            print(error)
            return 1

    print("PROCEED" if verdict.passed else f"SKIP: {verdict.reason}\n{verdict.detail}")
    for note in verdict.notes:
        print(f"  note: {note}")
    print(f"AI cost: ${budget.spent_here():.5f}")
    return 0


def launch_app(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="job-copilot")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="check the environment and exit")
    mode.add_argument("--init", action="store_true", help="set up the data folder and exit")
    mode.add_argument("--status", action="store_true", help="show jobs and AI spend, then exit")
    mode.add_argument(
        "--verify", metavar="FILE", help='check a job description; use "-" for piped text'
    )
    parser.add_argument("--title", default="", help="job title, for --verify")
    parser.add_argument("--company", default="", help="company name, for --verify")
    parser.add_argument("--location", default="", help="location on the listing, for --verify")
    args = parser.parse_args(argv)

    if args.check:
        return print_health()
    if args.init:
        return initialise()
    if args.status:
        return print_status()
    if args.verify:
        listing = Listing(company=args.company, title=args.title, location=args.location)
        return verify_text(args.verify, listing)

    uvicorn.run(create_app(), host=HOST, port=PORT)
    return 0


if __name__ == "__main__":
    raise SystemExit(launch_app())
