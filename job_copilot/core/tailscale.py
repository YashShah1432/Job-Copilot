"""The way from the phone to this laptop: Tailscale Serve, inside the user's own private network.

The user installs Tailscale and logs in to it. JobCopilot only tells it to pass requests from the
user's own devices on to the dashboard. It never uses Funnel, which opens a program to the internet.
"""

import json
import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from job_copilot.packaged import NO_WINDOW

DOWNLOAD = "https://tailscale.com/download"
_PORT = "443"
_LINK = re.compile(r"https://login\.tailscale\.com/\S+")

type State = Literal["missing", "stopped", "off", "on"]


class TailscaleError(Exception):
    """The way could not be opened. The message is safe to show."""


class ConsentNeededError(TailscaleError):
    """The user first has to allow HTTPS in their network, on a page of Tailscale."""

    def __init__(self, link: str) -> None:
        super().__init__("Tailscale asks you to allow secure addresses in your network once.")
        self.link = link


@dataclass(frozen=True)
class Way:
    """`host` is the name of this laptop in the user's network, if Tailscale knows it."""

    state: State
    host: str = ""


def look(address: str) -> Way:
    """Whether the way to `address`, such as http://127.0.0.1:8765, is open."""
    if _program() is None:
        return Way("missing")
    try:
        about = _read("status", "--json")
        host = str((about.get("Self") or {}).get("DNSName") or "").rstrip(".").lower()
        if about.get("BackendState") != "Running" or not host:
            return Way("stopped")
        return Way("on" if _target(host) == address else "off", host)
    except TailscaleError:
        return Way("stopped")


def open_way(address: str) -> str:
    """Let the user's own devices reach `address`. Returns the name they use for it.

    It stays open when the computer starts again.
    """
    way = look(address)
    if way.state == "missing":
        raise TailscaleError("Install Tailscale on this laptop first.")
    if way.state == "stopped":
        raise TailscaleError("Open Tailscale on this laptop and log in, then try again.")
    if (other := _target(way.host)) not in (None, address):
        raise TailscaleError(f"Tailscale already shows another program there: {other}")
    if _is_public(way.host):
        raise TailscaleError(
            "Tailscale Funnel is on for this laptop, so anybody could open the page from the"
            " internet. Switch Funnel off first."
        )
    if way.state == "off":
        answer = _run("serve", "--bg", f"--https={_PORT}", address)
        if link := _LINK.search(answer.stdout + answer.stderr):
            raise ConsentNeededError(link[0])
        if answer.returncode != 0:
            raise TailscaleError(f"Tailscale did not accept this. {_short(answer)}")
        if look(address).state != "on":
            raise TailscaleError("Tailscale did not open the way. Try again in a minute.")
    return way.host


def close_way(address: str) -> None:
    """Close it again. Does nothing if it is not open, or if it leads to another program."""
    if look(address).state != "on":
        return
    answer = _run("serve", f"--https={_PORT}", "off")
    if answer.returncode != 0:
        raise TailscaleError(f"Tailscale kept the way open. {_short(answer)}")


def _target(host: str) -> str | None:
    """Where the front page of this laptop leads now."""
    web = _read("serve", "status", "--json").get("Web") or {}
    handlers = (web.get(f"{host}:{_PORT}") or {}).get("Handlers") or {}
    if not handlers:
        return None
    front = handlers.get("/") or {}
    return str(front.get("Proxy") or "something else")


def _is_public(host: str) -> bool:
    allowed = _read("serve", "status", "--json").get("AllowFunnel") or {}
    return bool(allowed.get(f"{host}:{_PORT}"))


def _read(*arguments: str) -> dict[str, Any]:
    answer = _run(*arguments)
    try:
        found = json.loads(answer.stdout or "{}")
    except ValueError as error:
        raise TailscaleError(f"Tailscale gave no clear answer. {_short(answer)}") from error
    return found if isinstance(found, dict) else {}


def _short(answer: subprocess.CompletedProcess[str]) -> str:
    return " ".join((answer.stderr or answer.stdout).split())[:200]


def _program() -> Path | None:
    usual = Path(os.environ.get("PROGRAMFILES", r"C:\Program Files")) / "Tailscale/tailscale.exe"
    found = shutil.which("tailscale")
    return usual if usual.exists() else Path(found) if found else None


def _run(*arguments: str) -> subprocess.CompletedProcess[str]:
    program = _program()
    if program is None:
        raise TailscaleError("Tailscale is not installed.")
    try:
        return subprocess.run(  # noqa: S603 - fixed program, no shell
            [str(program), *arguments],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
            creationflags=NO_WINDOW,
            stdin=subprocess.DEVNULL,
            check=False,
        )
    except subprocess.TimeoutExpired as error:
        # It waits until the user has allowed something on the page it names.
        said = [
            part.decode(errors="replace") if isinstance(part, bytes) else part or ""
            for part in (error.stdout, error.stderr)
        ]
        return subprocess.CompletedProcess(error.cmd, 1, *said)
    except OSError as error:
        raise TailscaleError("Tailscale does not answer.") from error
