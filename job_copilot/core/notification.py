"""A message in the corner of the screen, through Windows itself."""

import logging
import os
import subprocess
import sys
from pathlib import Path

from job_copilot.packaged import NO_WINDOW

if sys.platform == "win32":
    import winreg

_LOG = logging.getLogger(__name__)
_APP = "JobCopilot"
# Lets Windows show the message under JobCopilot's name.
_KEY = rf"Software\Classes\AppUserModelId\{_APP}"
# The texts come through the environment, so that nothing in them can run as a command.
_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
$null = [Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime]
$kind = [Windows.UI.Notifications.ToastTemplateType]::ToastText02
$xml = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent($kind)
$texts = $xml.GetElementsByTagName('text')
$null = $texts.Item(0).AppendChild($xml.CreateTextNode($env:JOBCOPILOT_TITLE))
$null = $texts.Item(1).AppendChild($xml.CreateTextNode($env:JOBCOPILOT_TEXT))
$toast = [Windows.UI.Notifications.ToastNotification]::new($xml)
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($env:JOBCOPILOT_APP).Show($toast)
"""  # noqa: E501


def notify(title: str, text: str) -> bool:
    """Returns whether Windows took the message. A missing one is no reason to fail."""
    try:
        _show(title, text)
    except (OSError, subprocess.SubprocessError):
        _LOG.exception("The notification was not shown")
        return False
    return True


def _show(title: str, text: str) -> None:
    if sys.platform != "win32":
        raise OSError("Notifications work on Windows only.")
    folder = Path(os.environ.get("SYSTEMROOT", r"C:\Windows")) / "System32"
    program = folder / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    texts = {"JOBCOPILOT_APP": _APP, "JOBCOPILOT_TITLE": title, "JOBCOPILOT_TEXT": text}
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, _KEY) as key:
        winreg.SetValueEx(key, "DisplayName", 0, winreg.REG_SZ, _APP)
    subprocess.run(  # noqa: S603 - a fixed script, no shell
        [str(program), "-NoProfile", "-NonInteractive", "-Command", _SCRIPT],
        env=os.environ | texts,
        capture_output=True,
        timeout=60,
        creationflags=NO_WINDOW,
        check=True,
    )
