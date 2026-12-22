"""Command-line entry point."""

import argparse
from collections.abc import Sequence

import uvicorn

from job_copilot.core.health import run_health_checks
from job_copilot.core.paths import get_user_data_dir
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


def launch_app(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="job-copilot")
    parser.add_argument("--check", action="store_true", help="check the environment and exit")
    args = parser.parse_args(argv)

    if args.check:
        return print_health()

    uvicorn.run(create_app(), host=HOST, port=PORT)
    return 0


if __name__ == "__main__":
    raise SystemExit(launch_app())
