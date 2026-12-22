"""Command-line entry point."""

import argparse
from collections.abc import Sequence

import uvicorn

from job_copilot import commands
from job_copilot.core.filters import Listing
from job_copilot.ui.server import create_app

HOST = "127.0.0.1"
PORT = 8765


def launch_app(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="job-copilot")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="check the environment")
    mode.add_argument("--init", action="store_true", help="set up the data folder")
    mode.add_argument("--status", action="store_true", help="show jobs and AI spend")
    mode.add_argument("--resume", action="store_true", help="make a PDF of the base resume")
    mode.add_argument(
        "--verify", metavar="FILE", help='check a job description; use "-" for piped text'
    )
    mode.add_argument(
        "--tailor", metavar="FILE", help="check a job description and tailor a resume to it"
    )
    parser.add_argument("--title", default="", help="job title, for --verify and --tailor")
    parser.add_argument("--company", default="", help="company, for --verify and --tailor")
    parser.add_argument("--location", default="", help="location, for --verify and --tailor")
    args = parser.parse_args(argv)

    if args.check:
        return commands.print_health()
    if args.init:
        return commands.initialise()
    if args.status:
        return commands.print_status()
    if args.resume:
        return commands.make_general_resume()
    if source := args.verify or args.tailor:
        listing = Listing(company=args.company, title=args.title, location=args.location)
        return commands.check_job(source, listing, make_resume=bool(args.tailor))

    uvicorn.run(create_app(), host=HOST, port=PORT)
    return 0


if __name__ == "__main__":
    raise SystemExit(launch_app())
