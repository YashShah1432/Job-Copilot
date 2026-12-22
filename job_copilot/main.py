"""Command-line entry point."""

import argparse
from collections.abc import Sequence
from contextlib import closing

import uvicorn

from job_copilot.core.budget import AiBudget
from job_copilot.core.database import DATABASE_NAME, open_database
from job_copilot.core.health import run_health_checks
from job_copilot.core.jobs import JobStore
from job_copilot.core.legacy_import import import_ledger
from job_copilot.core.paths import get_user_data_dir
from job_copilot.core.settings import Config, Profile, load_settings, save_settings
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


def launch_app(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="job-copilot")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="check the environment and exit")
    mode.add_argument("--init", action="store_true", help="set up the data folder and exit")
    mode.add_argument("--status", action="store_true", help="show jobs and AI spend, then exit")
    args = parser.parse_args(argv)

    if args.check:
        return print_health()
    if args.init:
        return initialise()
    if args.status:
        return print_status()

    uvicorn.run(create_app(), host=HOST, port=PORT)
    return 0


if __name__ == "__main__":
    raise SystemExit(launch_app())
