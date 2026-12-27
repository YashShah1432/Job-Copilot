"""One piece of work at a time, also between dashboard, terminal and daily search."""

import sys
from pathlib import Path
from typing import BinaryIO, Self

if sys.platform == "win32":
    import msvcrt
else:
    import fcntl

LOCK_NAME = "run.lock"


class BusyError(Exception):
    def __init__(self) -> None:
        super().__init__(
            "JobCopilot is already working somewhere else, for example on the daily search. "
            "Try again when that is done."
        )


class RunLock:
    """Held from the start until `release`. Windows frees it even if the program is killed."""

    def __init__(self, data_dir: Path) -> None:
        """Raises BusyError if the lock is taken."""
        data_dir.mkdir(parents=True, exist_ok=True)
        self._file = (data_dir / LOCK_NAME).open("a+b")
        try:
            _lock(self._file)
        except OSError as error:
            self._file.close()
            raise BusyError from error

    def release(self) -> None:
        with self._file:
            _unlock(self._file)

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self.release()


def _lock(file: BinaryIO) -> None:
    file.seek(0)
    if sys.platform == "win32":
        msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)


def _unlock(file: BinaryIO) -> None:
    file.seek(0)
    if sys.platform == "win32":
        msvcrt.locking(file.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        fcntl.flock(file, fcntl.LOCK_UN)
