"""JobCopilot without its window: does it stay, start with Windows, keep the laptop awake?"""

import ctypes
import sys
import threading
from ctypes import wintypes
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from job_copilot.core.settings import load_settings, save_settings
from job_copilot.packaged import own_command

if sys.platform == "win32":
    import winreg

FILE_NAME = "background.json"
CHECK_SECONDS = 30
UNUSED_SECONDS = 60  # after this long, nobody seems to be at the laptop
# Windows lists what stands here under Settings, Apps, Startup. It can be switched off there too.
_STARTUP = r"Software\Microsoft\Windows\CurrentVersion\Run"
_NAME = "JobCopilot"
_UNTIL_CHANGED, _SYSTEM = 0x80000000, 0x00000001


class Background(BaseModel):
    model_config = ConfigDict(extra="ignore")  # a wrong name here must not keep the window shut

    # Whether JobCopilot goes on near the clock once its window is closed.
    stays: bool = True
    # Whether the user was told where it went, which one message is enough for.
    was_told: bool = False
    # Also while there is nothing to do, so that a phone always reaches it. Only while plugged in.
    keeps_awake: bool = False


def load_background(data_dir: Path) -> Background:
    try:
        return load_settings(data_dir / FILE_NAME, Background)
    except (OSError, ValueError):
        return Background()


def save_background(data_dir: Path, background: Background) -> None:
    save_settings(data_dir / FILE_NAME, background)


def starts_with_windows() -> bool:
    return _startup_entry() is not None


def start_with_windows(wanted: bool) -> None:
    """From the next time on that the user logs in to Windows. Its window stays closed then."""
    program, arguments, _ = own_command("--background")
    _write_startup_entry(f'"{program}" {arguments}' if wanted else None)


def stay_awake() -> None:
    """Keep the computer from falling asleep by itself for as long as this thread goes on.

    The screen may still go dark. Closing the lid, or the user, can still send it to sleep.
    """
    _set_state(_UNTIL_CHANGED | _SYSTEM)


class Waker:
    """Keeps the computer awake between two runs too, if the user wants that."""

    def __init__(self, data_dir: Path) -> None:
        self._data_dir = data_dir
        self._end = threading.Event()
        self._look = threading.Event()

    def start(self) -> None:
        threading.Thread(target=self._watch, name="waker", daemon=True).start()

    def look_again(self) -> None:
        """The user just changed what they want."""
        self._look.set()

    def stop(self) -> None:
        self._end.set()
        self._look.set()

    def _watch(self) -> None:
        was_awake = False
        while not self._end.is_set():
            self._look.clear()
            must = load_background(self._data_dir).keeps_awake and is_plugged_in()
            if must != was_awake:
                _set_state(_UNTIL_CHANGED | (_SYSTEM if must else 0))
                was_awake = must
            self._look.wait(CHECK_SECONDS)


class _Power(ctypes.Structure):
    _fields_ = (
        ("plugged_in", ctypes.c_ubyte),
        ("battery", ctypes.c_ubyte),
        ("percent", ctypes.c_ubyte),
        ("saver", ctypes.c_ubyte),
        ("seconds", wintypes.DWORD),
        ("full_seconds", wintypes.DWORD),
    )


class _LastInput(ctypes.Structure):
    _fields_ = (("size", wintypes.UINT), ("time", wintypes.DWORD))


def is_plugged_in() -> bool:
    if sys.platform != "win32":
        return False
    power = _Power()
    known = ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(power))
    return bool(known) and power.plugged_in == 1


def seconds_unused() -> float:
    """How long ago somebody last used the mouse or the keyboard of this laptop."""
    if sys.platform != "win32":
        return 0
    last = _LastInput(ctypes.sizeof(_LastInput))
    if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(last)):
        return 0
    # Both count milliseconds since Windows started, and begin again after 49 days.
    now: int = ctypes.windll.kernel32.GetTickCount() & 0xFFFFFFFF
    return float((now - last.time) & 0xFFFFFFFF) / 1000


def _set_state(state: int) -> None:
    if sys.platform == "win32":
        ctypes.windll.kernel32.SetThreadExecutionState(ctypes.c_uint(state))


def _startup_entry() -> str | None:
    if sys.platform != "win32":
        return None
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _STARTUP) as key:
            return str(winreg.QueryValueEx(key, _NAME)[0])
    except OSError:
        return None


def _write_startup_entry(command: str | None) -> None:
    if sys.platform != "win32":
        raise ValueError("JobCopilot can start by itself on Windows only.")
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, _STARTUP) as key:
        if command is not None:
            winreg.SetValueEx(key, _NAME, 0, winreg.REG_SZ, command)
        elif _startup_entry() is not None:
            winreg.DeleteValue(key, _NAME)
