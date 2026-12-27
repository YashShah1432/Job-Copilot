"""Command-line entry point."""

import argparse
import io
import sys
from collections.abc import Sequence

from job_copilot import (
    apply_commands,
    browser_commands,
    commands,
    prepare_commands,
    search_commands,
)
from job_copilot.core.database import DATABASE_NAME
from job_copilot.core.filters import Listing
from job_copilot.core.paths import get_user_data_dir
from job_copilot.packaged import is_packaged, prepare
from job_copilot.ui.server import serve


def launch_app(argv: Sequence[str] | None = None) -> int:
    if is_packaged():
        prepare(get_user_data_dir())
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(errors="replace")  # an old console may not know every character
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
    mode.add_argument(
        "--confirm-points", action="store_true", help="confirm the resume texts drafted for you"
    )
    mode.add_argument(
        "--login", metavar="SITE", help="log in by hand and save it; a portal name or a link"
    )
    mode.add_argument(
        "--apply", metavar="URL", help="check a job, tailor the resume and help you apply"
    )
    mode.add_argument(
        "--search",
        metavar="SITE",
        nargs="?",
        const=search_commands.ALL,
        help="find new jobs, on every site or on one",
    )
    mode.add_argument(
        "--prepare",
        action="store_true",
        help="check the jobs that were found and make resumes for the best ones",
    )
    mode.add_argument("--next", action="store_true", help="go through the jobs that were found")
    mode.add_argument("--fill", metavar="URL", help="fill in an application; you submit it")
    mode.add_argument(
        "--gmail", action="store_true", help="save application emails in your Gmail drafts"
    )
    mode.add_argument("--practice", action="store_true", help="try the form filler safely")
    parser.add_argument(
        "--resume-file", metavar="PDF", help="resume to attach, for --fill and --practice"
    )
    parser.add_argument("--title", default="", help="job title, for --verify and --tailor")
    parser.add_argument("--company", default="", help="company, for --verify, --tailor and --fill")
    parser.add_argument("--location", default="", help="location, for --verify and --tailor")
    args = parser.parse_args(argv)

    # Older Windows consoles cannot show every character a job may contain.
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(errors="replace")

    if args.check:
        return commands.print_health()
    if args.init:
        return commands.initialise()
    if args.status:
        return commands.print_status()
    if args.gmail:
        return commands.connect_gmail()
    if args.resume:
        return commands.make_general_resume()
    if args.confirm_points:
        return browser_commands.confirm_points()
    if args.login:
        return browser_commands.log_in(args.login)
    if args.apply:
        return apply_commands.apply_to_job(args.apply)
    if args.search:
        return search_commands.find_jobs(args.search)
    if args.prepare:
        return prepare_commands.prepare_jobs()
    if args.next:
        return apply_commands.apply_to_next()
    if args.fill:
        return browser_commands.fill_application(args.fill, args.resume_file, args.company)
    if args.practice:
        return browser_commands.practise(args.resume_file)
    if source := args.verify or args.tailor:
        listing = Listing(company=args.company, title=args.title, location=args.location)
        return commands.check_job(source, listing, make_resume=bool(args.tailor))

    if not (get_user_data_dir() / DATABASE_NAME).exists():
        commands.initialise()
    return serve()


if __name__ == "__main__":
    raise SystemExit(launch_app())
