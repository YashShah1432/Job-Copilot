"""The lock of the dashboard on a phone: fingerprint, face or the phone's own screen lock.

The phone keeps a key that it only uses after it has recognised its owner (WebAuthn). JobCopilot
knows the public half and checks here that it was really used, for this address and this moment.
The fingerprint itself never leaves the phone.
"""

import base64
import binascii
import hashlib
import hmac
import json
import secrets
import threading
import time
from dataclasses import dataclass

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.serialization import load_der_public_key

UNUSED_SECONDS = 5 * 60  # locked again after this long without use
LONGEST_SECONDS = 12 * 3600  # and after this long in any case
_CHALLENGE_SECONDS = 2 * 60
_WAS_PRESENT, _WAS_RECOGNISED = 0x01, 0x04  # flags that the phone's hardware signs


class LockError(Exception):
    """The phone stays locked. The message is safe to show."""


@dataclass
class _Visit:
    since: float
    last: float


class PhoneLocks:
    """Which phones are unlocked now. It starts empty, so a restart locks them all."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._challenges: dict[str, tuple[str, float]] = {}
        self._visits: dict[str, _Visit] = {}

    def challenge(self, phone_id: str) -> str:
        """What the phone has to sign next. It works once, so an old signature is worthless."""
        text = encode(secrets.token_bytes(32))
        with self._lock:
            self._challenges[phone_id] = (text, time.monotonic() + _CHALLENGE_SECONDS)
        return text

    def is_open(self, phone_id: str) -> bool:
        """Whether it is unlocked. Asking counts as using it."""
        now = time.monotonic()
        with self._lock:
            visit = self._visits.get(phone_id)
            if visit is None:
                return False
            if now - visit.last > UNUSED_SECONDS or now - visit.since > LONGEST_SECONDS:
                del self._visits[phone_id]
                return False
            visit.last = now
            return True

    def check_new_key(
        self, phone_id: str, host: str, public_key: str, client_data: str, device_data: str
    ) -> None:
        """Before a key is kept: it was made just now, here, by somebody the phone recognised."""
        self._check(phone_id, host, "webauthn.create", client_data, device_data)
        _load(public_key)
        self._open(phone_id)

    def unlock(
        self,
        phone_id: str,
        host: str,
        public_key: str,
        client_data: str,
        device_data: str,
        signature: str,
    ) -> None:
        self._check(phone_id, host, "webauthn.get", client_data, device_data)
        signed = decode(device_data) + hashlib.sha256(decode(client_data)).digest()
        try:
            _load(public_key).verify(decode(signature), signed, ec.ECDSA(SHA256()))
        except InvalidSignature as error:
            raise LockError("This is not the lock that was set up on this phone.") from error
        self._open(phone_id)

    def _open(self, phone_id: str) -> None:
        now = time.monotonic()
        with self._lock:
            self._visits[phone_id] = _Visit(now, now)

    def _check(
        self, phone_id: str, host: str, action: str, client_data: str, device_data: str
    ) -> None:
        with self._lock:
            expected, until = self._challenges.pop(phone_id, ("", 0.0))
        try:
            about = json.loads(decode(client_data))
            given = (about["type"], about["origin"], bool(about.get("crossOrigin")))
            challenge = str(about["challenge"])
        except (ValueError, KeyError, TypeError, AttributeError) as error:
            raise LockError("The phone sent something unexpected. Try again.") from error
        is_fresh = bool(expected) and hmac.compare_digest(challenge.encode(), expected.encode())
        if not is_fresh or time.monotonic() > until:
            raise LockError("That took too long. Try again.")
        if given != (action, f"https://{host}", False):
            raise LockError("The phone sent something unexpected. Try again.")
        device = decode(device_data)
        # 32 bytes that stand for the address, one with the flags, four with a counter
        if len(device) < 37 or device[:32] != hashlib.sha256(host.encode()).digest():
            raise LockError("The phone sent something unexpected. Try again.")
        if not (device[32] & _WAS_PRESENT and device[32] & _WAS_RECOGNISED):
            raise LockError("Use your fingerprint, your face or the phone's screen lock.")


def _load(public_key: str) -> ec.EllipticCurvePublicKey:
    try:
        key = load_der_public_key(decode(public_key))
    except ValueError as error:
        raise LockError("This phone uses a kind of key that JobCopilot does not know.") from error
    if not isinstance(key, ec.EllipticCurvePublicKey) or not isinstance(key.curve, ec.SECP256R1):
        raise LockError("This phone uses a kind of key that JobCopilot does not know.")
    return key


def encode(data: bytes) -> str:
    """The way WebAuthn writes bytes as text."""
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def decode(text: str) -> bytes:
    try:
        return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
    except (binascii.Error, ValueError) as error:
        raise LockError("The phone sent something unexpected. Try again.") from error
