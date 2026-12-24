"""Saved logins and passwords, encrypted so that only this Windows user can read them."""

import ctypes
import json
import os
import re
import sys
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from job_copilot.core.job_url import PORTAL_DOMAINS, employer_host, identify_site

# Playwright's "storage state": cookies and local storage.
type SessionState = dict[str, Any]

_NO_WINDOW = 0x1  # CRYPTPROTECT_UI_FORBIDDEN


class VaultError(Exception):
    """A login could not be saved or read. The message is safe to show."""


def session_key(url: str) -> str:
    """Which saved login a page uses. Employers on a shared system have separate accounts."""
    site = identify_site(url)
    return site if site in PORTAL_DOMAINS else employer_host(url)


def only_site_data(key: str, state: SessionState) -> SessionState:
    """Drop data from other sites, such as the Google account used to sign in."""
    domains = PORTAL_DOMAINS.get(key, (key,))

    def belongs(host: str, *, cookie: bool = False) -> bool:
        host = host.removeprefix(".")
        for domain in domains:
            if host == domain or host.endswith(f".{domain}"):
                return True
            # A cookie for .keka.com is also sent to acme.keka.com.
            if cookie and domain.endswith(f".{host}"):
                return True
        return False

    return {
        "cookies": [c for c in state["cookies"] if belongs(c["domain"], cookie=True)],
        "origins": [o for o in state["origins"] if belongs(urlsplit(o["origin"]).hostname or "")],
    }


class SessionVault:
    def __init__(self, data_dir: Path) -> None:
        self._folder = data_dir / "cookies"

    def has(self, key: str) -> bool:
        """Whether a login was saved. It may have expired since."""
        return self._path(key).exists()

    def load(self, key: str) -> SessionState | None:
        path = self._path(key)
        if not path.exists():
            return None
        try:
            state: SessionState = json.loads(read_encrypted(path, key))
        except (OSError, ValueError) as error:
            raise VaultError(
                f"The saved login for {key} cannot be read. Run: job-copilot --login {key}"
            ) from error
        return state

    def save(self, key: str, state: SessionState) -> None:
        write_encrypted(self._path(key), key, json.dumps(only_site_data(key, state)).encode())

    def _path(self, key: str) -> Path:
        if not re.fullmatch(r"[a-z0-9][a-z0-9.-]*", key) or ".." in key:
            raise ValueError(f"Not a site name: {key!r}")
        return self._folder / f"{key}.session"


def write_encrypted(path: Path, key: str, data: bytes) -> None:
    encrypted = _crypt(data, key, protect=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f"{path.name}.tmp")
    temporary.write_bytes(encrypted)
    os.replace(temporary, path)


def read_encrypted(path: Path, key: str) -> bytes:
    """Raises OSError if the file was made by another Windows user, or for another key."""
    return _crypt(path.read_bytes(), key, protect=False)


class _Blob(ctypes.Structure):
    _fields_ = (("size", ctypes.c_uint32), ("data", ctypes.c_void_p))


def _crypt(data: bytes, key: str, *, protect: bool) -> bytes:
    """Encrypt or decrypt with Windows DPAPI. The key must match to decrypt."""
    if sys.platform != "win32":
        raise VaultError("Saved logins are only supported on Windows so far.")

    def blob(content: bytes) -> tuple[_Blob, Any]:
        buffer = ctypes.create_string_buffer(content, len(content))
        # The buffer is returned as well, to keep it in memory during the call.
        return _Blob(len(content), ctypes.cast(buffer, ctypes.c_void_p)), buffer

    source, _source_buffer = blob(data)
    entropy, _entropy_buffer = blob(f"JobCopilot:{key}".encode())
    result = _Blob()
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    function = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    ok = function(
        ctypes.byref(source),
        None,
        ctypes.byref(entropy),
        None,
        None,
        ctypes.c_uint32(_NO_WINDOW),
        ctypes.byref(result),
    )
    if not ok:
        raise OSError(f"Windows encryption failed (error {ctypes.get_last_error()})")
    try:
        return ctypes.string_at(result.data, result.size)
    finally:
        kernel32 = ctypes.WinDLL("kernel32")
        kernel32.LocalFree.argtypes = [ctypes.c_void_p]
        kernel32.LocalFree(result.data)
