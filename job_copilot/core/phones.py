"""The phones that may open the dashboard from afar (`phones.json`).

Each one was let in by the user at the laptop. Only a hash of its secret is kept.
"""

import hashlib
import hmac
import logging
import secrets
import threading
import time
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from job_copilot.core.settings import load_settings, save_settings
from job_copilot.core.web_push import Subscription

FILE_NAME = "phones.json"
CODE_SECONDS = 300
MAX_PHONES = 5
_SEEN_EVERY = timedelta(minutes=10)  # often enough, without writing the file at each request
_LOG = logging.getLogger(__name__)


class PairingError(Exception):
    """A phone is not let in. The message is safe to show."""


class Phone(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    name: str = Field(min_length=1, max_length=60)
    secret_hash: str
    paired_at: datetime
    seen_at: datetime
    # The lock the user switched on: which key of the phone opens it, and its public half.
    key_id: str = Field(default="", max_length=1000)
    public_key: str = Field(default="", max_length=1000)
    # Where its notifications go, once the user switched them on, and which ones they do not want.
    push: Subscription | None = None
    quiet_about: list[str] = []

    @property
    def has_lock(self) -> bool:
        return bool(self.public_key)


class _File(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Under which name the laptop is reached. Empty while no phone may.
    host: str = ""
    phones: list[Phone] = []


class PhoneBook:
    """Used by all requests at once. Only the running dashboard writes the file."""

    def __init__(self, data_dir: Path) -> None:
        self._path = data_dir / FILE_NAME
        self._lock = threading.RLock()
        self._code: tuple[str, float] | None = None
        try:
            self._file = load_settings(self._path, _File)
        except (OSError, ValueError):
            _LOG.exception("The phones cannot be read, so none is let in")
            self._file = _File()

    @property
    def host(self) -> str:
        return self._file.host

    def set_host(self, host: str) -> None:
        with self._lock:
            if host != self._file.host:
                self._file.host = host
                self._save()

    def all(self) -> list[Phone]:
        with self._lock:
            return [phone.model_copy() for phone in self._file.phones]

    def invite(self) -> str:
        """A code that lets in one phone, for a short time. Any code before it is void."""
        with self._lock:
            code = secrets.token_urlsafe(32)
            self._code = (code, time.monotonic() + CODE_SECONDS)
            return code

    def pair(self, code: str, name: str) -> tuple[Phone, str]:
        """The new phone, and the secret that only it will know."""
        with self._lock:
            expected, until = self._code or ("", 0.0)
            is_right = bool(expected) and hmac.compare_digest(code.encode(), expected.encode())
            if not is_right or time.monotonic() > until:
                raise PairingError(
                    "This code is no longer valid. Show a new one on the laptop and scan it."
                )
            self._code = None
            if len(self._file.phones) >= MAX_PHONES:
                raise PairingError(
                    f"{MAX_PHONES} phones are connected already. Remove one on the laptop first."
                )
            secret = secrets.token_urlsafe(32)
            now = datetime.now(UTC)
            phone = Phone(
                id=secrets.token_hex(8),
                name=" ".join(name.split())[:60] or "Phone",
                secret_hash=_hash(secret),
                paired_at=now,
                seen_at=now,
            )
            self._file.phones.append(phone)
            self._save()
            return phone.model_copy(), secret

    def find(self, secret: str) -> Phone | None:
        """The phone with this secret, if it is still let in."""
        if not secret:
            return None
        known = _hash(secret)
        with self._lock:
            for phone in self._file.phones:
                if hmac.compare_digest(phone.secret_hash, known):
                    now = datetime.now(UTC)
                    if now - phone.seen_at > _SEEN_EVERY:
                        phone.seen_at = now
                        self._save()
                    return phone.model_copy()
        return None

    def get(self, phone_id: str) -> Phone:
        """Raises KeyError if it was removed."""
        with self._lock:
            for phone in self._file.phones:
                if phone.id == phone_id:
                    return phone.model_copy()
        raise KeyError(phone_id)

    def set_lock(self, phone_id: str, key_id: str, public_key: str) -> None:
        """Lock this phone with its own key, or no longer if both are empty."""
        with self._lock:
            phone = next((phone for phone in self._file.phones if phone.id == phone_id), None)
            if phone is None:
                raise KeyError(phone_id)
            phone.key_id, phone.public_key = key_id, public_key
            self._save()

    def set_push(
        self, phone_id: str, push: Subscription | None, quiet_about: Sequence[str] | None = None
    ) -> None:
        """Send notifications there from now on, or none. Without `quiet_about`, that stays."""
        with self._lock:
            phone = next((phone for phone in self._file.phones if phone.id == phone_id), None)
            if phone is None:
                raise KeyError(phone_id)
            quiet = phone.quiet_about if quiet_about is None else list(map(str, quiet_about))
            if (phone.push, phone.quiet_about) != (push, quiet):
                phone.push, phone.quiet_about = push, quiet
                self._save()

    def remove(self, phone_id: str) -> None:
        """From now on it is a stranger again. Raises KeyError if there is none."""
        with self._lock:
            left = [phone for phone in self._file.phones if phone.id != phone_id]
            if len(left) == len(self._file.phones):
                raise KeyError(phone_id)
            self._file.phones = left
            self._save()

    def _save(self) -> None:
        save_settings(self._path, self._file)


def _hash(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()
