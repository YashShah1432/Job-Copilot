"""What is different when JobCopilot runs as a Windows program, without Python or a terminal."""

import ctypes
import logging
import os
import re
import subprocess
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

LOG_NAME = "errors.log"
# Programs started from one without a terminal would show an empty terminal window.
NO_WINDOW = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0


def is_packaged() -> bool:
    return bool(getattr(sys, "frozen", False))


def own_command(option: str) -> tuple[Path, str, Path]:
    """Program, arguments and folder with which Windows can start JobCopilot by itself."""
    program = Path(sys.executable)
    if is_packaged():
        return program, option, program.parent
    # Python without a terminal window.
    silent = program.with_name("pythonw.exe")
    project = Path(__file__).resolve().parents[1]
    return silent if silent.exists() else program, f"-P -m job_copilot.main {option}", project


def prepare(data_dir: Path) -> None:
    """Call this first. Problems go to a file, since there is no terminal to show them."""
    for name in ("stdout", "stderr"):
        if getattr(sys, name) is None:
            setattr(sys, name, open(os.devnull, "w", encoding="utf-8"))  # noqa: SIM115
    if folder := os.environ.get("LOCALAPPDATA"):
        # Playwright would look inside the program. This is where it is without packaging too.
        os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(Path(folder) / "ms-playwright"))
    log = RotatingFileHandler(
        data_dir / LOG_NAME, maxBytes=1_000_000, backupCount=1, encoding="utf-8", delay=True
    )
    log.setFormatter(_Formatter("%(asctime)s %(name)s: %(message)s"))
    logging.getLogger().addHandler(log)


def show_message(text: str) -> None:
    """A small window with this text, for problems before the dashboard is there."""
    if sys.platform == "win32":
        ctypes.windll.user32.MessageBoxW(None, text, "JobCopilot", 0x40)


class _Formatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        # What follows the "?" in an address can be a login token.
        return re.sub(r"(https?://[^\s?#]*)[?#][^\s\"']*", r"\1?...", super().format(record))
