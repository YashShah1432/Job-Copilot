"""The daily search as a task in Windows' own Task Scheduler, which the user can also see there."""

import os
import re
import subprocess
import sys
import tempfile
from datetime import datetime, time, timedelta
from pathlib import Path
from xml.etree import ElementTree
from xml.sax.saxutils import escape

from job_copilot.packaged import NO_WINDOW, is_packaged

TASK_NAME = "JobCopilot daily search"
_SPACE = "{http://schemas.microsoft.com/windows/2004/02/mit/task}"
# It runs as the user, without extra rights, and only while they are logged in. If the computer was
# off at that time, it runs as soon as it can.
_TASK = """<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>Looks for new jobs and prepares resumes. Change it in JobCopilot, Settings.\
</Description>
  </RegistrationInfo>
  <Triggers>
    <CalendarTrigger>
      <StartBoundary>{start}</StartBoundary>
      <ScheduleByDay><DaysInterval>1</DaysInterval></ScheduleByDay>
    </CalendarTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <StartWhenAvailable>true</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>true</RunOnlyIfNetworkAvailable>
    <ExecutionTimeLimit>PT2H</ExecutionTimeLimit>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{command}</Command>
      <Arguments>{arguments}</Arguments>
      <WorkingDirectory>{folder}</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"""


class ScheduleError(Exception):
    """The task cannot be changed. The message is safe to show."""


def scheduled_time() -> time | None:
    """When the daily search runs, or None if it is off."""
    if sys.platform != "win32":
        return None
    try:
        found = _schtasks("/Query", "/TN", TASK_NAME, "/XML")
    except ScheduleError:
        return None
    if found.returncode != 0:
        return None
    try:
        # Its first line names an encoding that the output does not have.
        text = re.sub(r"^.*?<\?xml.*?\?>", "", found.stdout, count=1, flags=re.DOTALL)
        start = ElementTree.fromstring(text.strip()).findtext(f".//{_SPACE}StartBoundary")  # noqa: S314 - from Windows itself
        return datetime.fromisoformat(start or "").time().replace(second=0, tzinfo=None)
    except (ElementTree.ParseError, ValueError):
        return None


def schedule(at: time) -> None:
    """Run the daily search at this time from now on."""
    if sys.platform != "win32":
        raise ScheduleError("The daily search works on Windows only.")
    program, arguments, folder = _command()
    task = _TASK.format(
        start=_next(at, datetime.now()).isoformat(timespec="seconds"),
        command=escape(str(program)),
        arguments=escape(arguments),
        folder=escape(str(folder)),
    )
    with tempfile.TemporaryDirectory() as temporary:
        path = Path(temporary) / "task.xml"
        path.write_text(task, encoding="utf-16")
        made = _schtasks("/Create", "/TN", TASK_NAME, "/XML", str(path), "/F")
    if made.returncode != 0:
        raise ScheduleError(f"Windows did not accept the daily search. {made.stderr.strip()}")


def unschedule() -> None:
    """Turn the daily search off. Does nothing if it is off already."""
    if sys.platform != "win32" or _schtasks("/Query", "/TN", TASK_NAME).returncode != 0:
        return
    removed = _schtasks("/Delete", "/TN", TASK_NAME, "/F")
    if removed.returncode != 0:
        raise ScheduleError(f"Windows kept the daily search. {removed.stderr.strip()}")


def _next(at: time, now: datetime) -> datetime:
    """A start in the past could count as missed, and Windows would make up for it at once."""
    today = datetime.combine(now.date(), at)
    return today if today > now else today + timedelta(days=1)


def _command() -> tuple[Path, str, Path]:
    program = Path(sys.executable)
    if is_packaged():
        return program, "--daily", program.parent
    # Python without a terminal window.
    silent = program.with_name("pythonw.exe")
    project = Path(__file__).resolve().parents[2]
    return silent if silent.exists() else program, "-P -m job_copilot.main --daily", project


def _schtasks(*arguments: str) -> subprocess.CompletedProcess[str]:
    program = Path(os.environ.get("SYSTEMROOT", r"C:\Windows")) / "System32" / "schtasks.exe"
    try:
        return subprocess.run(  # noqa: S603 - fixed program, no shell
            [str(program), *arguments],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=30,
            creationflags=NO_WINDOW,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise ScheduleError("Windows' Task Scheduler does not answer.") from error
