"""Notifications for the phone, through the service its browser uses (Web Push, RFC 8030).

Google passes them on for Chrome, also while the page is closed. What they say is encrypted here
for that one phone (RFC 8291), so the service only sees that there is one.
"""

import base64
import binascii
import hashlib
import json
import os
import threading
import time
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

import httpx2
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.hazmat.primitives.serialization import (
    Encoding,
    NoEncryption,
    PrivateFormat,
    PublicFormat,
    load_der_private_key,
)
from pydantic import BaseModel, ConfigDict, Field, field_validator

from job_copilot.core.vault import VaultError, read_encrypted, write_encrypted

KEY_FILE = "notifications.secret"
KEPT_SECONDS = 24 * 3600  # how long the service tries to reach a phone that is off
MAX_BYTES = 3000  # the services take about 4000, encrypted
_PROOF_SECONDS = 12 * 3600
_RECORD_SIZE = 4096
# A phone names the address, so only those of the known services are ever called.
_SERVICES = (".googleapis.com", ".google.com", ".push.services.mozilla.com")
_GONE = (404, 410)
_making_key = threading.Lock()


class PushError(Exception):
    """A notification was not taken. The message is safe to show."""


class PushGoneError(PushError):
    """The phone no longer wants any, for example because its browser was reset."""


class Subscription(BaseModel):
    """Where a phone gets its notifications, and the keys that only it can open them with."""

    model_config = ConfigDict(extra="forbid")

    endpoint: str = Field(max_length=2000)
    public_key: str = Field(max_length=200)
    secret: str = Field(max_length=100)

    @field_validator("endpoint")
    @classmethod
    def _is_known(cls, endpoint: str) -> str:
        parts = urlsplit(endpoint)
        known = (parts.hostname or "").endswith(_SERVICES)
        if parts.scheme != "https" or not known or parts.netloc != parts.hostname:
            raise ValueError("JobCopilot does not know this browser's notification service.")
        return endpoint

    @field_validator("public_key")
    @classmethod
    def _is_key(cls, public_key: str) -> str:
        _load_public(public_key)
        return public_key

    @field_validator("secret")
    @classmethod
    def _is_secret(cls, secret: str) -> str:
        if len(_decode(secret)) != 16:
            raise ValueError("The phone sent something unexpected.")
        return secret


class PushKey:
    """Tells the service that a notification comes from this JobCopilot and nobody else."""

    def __init__(self, key: ec.EllipticCurvePrivateKey) -> None:
        self._key = key

    @classmethod
    def of(cls, data_dir: Path) -> "PushKey":
        """The key of this data folder, which is made the first time it is needed."""
        path = data_dir / KEY_FILE
        try:
            with _making_key:
                return cls._load_or_make(path)
        except (OSError, ValueError, VaultError) as error:
            raise PushError("The key for notifications cannot be read.") from error

    @classmethod
    def _load_or_make(cls, path: Path) -> "PushKey":
        if path.exists():
            key = load_der_private_key(read_encrypted(path, KEY_FILE), None)
            if not isinstance(key, ec.EllipticCurvePrivateKey):
                raise ValueError("Another kind of key")
            return cls(key)
        new = ec.generate_private_key(ec.SECP256R1())
        data = new.private_bytes(Encoding.DER, PrivateFormat.PKCS8, NoEncryption())
        write_encrypted(path, KEY_FILE, data)
        return cls(new)

    @property
    def public(self) -> str:
        return _encode(_raw(self._key.public_key()))

    def proof(self, endpoint: str, now: float | None = None) -> str:
        """The `Authorization` header for this service (RFC 8292). It names nobody."""
        parts = urlsplit(endpoint)
        about = {
            "aud": f"{parts.scheme}://{parts.netloc}",
            "exp": int(now or time.time()) + _PROOF_SECONDS,
        }
        text = ".".join(_encode(json.dumps(p).encode()) for p in ({"alg": "ES256"}, about))
        r, s = decode_dss_signature(self._key.sign(text.encode(), ec.ECDSA(SHA256())))
        signature = _encode(r.to_bytes(32) + s.to_bytes(32))
        return f"vapid t={text}.{signature}, k={self.public}"


def send_push(
    http: httpx2.Client,
    key: PushKey,
    subscription: Subscription,
    data: bytes,
    *,
    urgency: Literal["normal", "high"] = "normal",
    topic: str = "",
) -> None:
    """Hand one notification to the service. Of those with the same topic, only the last stays.

    Raises PushGoneError, PushError, or an httpx2 error if the service cannot be reached.
    """
    headers = {
        "Authorization": key.proof(subscription.endpoint),
        "Content-Encoding": "aes128gcm",
        "Content-Type": "application/octet-stream",
        "TTL": str(KEPT_SECONDS),
        "Urgency": urgency,
    }
    if topic:  # at most 32 letters, so its hash stands for it
        headers["Topic"] = _encode(hashlib.sha256(topic.encode()).digest()[:24])
    answer = http.post(
        subscription.endpoint,
        content=encrypt(data, subscription.public_key, subscription.secret),
        headers=headers,
        follow_redirects=False,
    )
    if answer.status_code in _GONE:
        raise PushGoneError("This phone takes no notifications any more. Switch them on again.")
    if not answer.is_success:
        raise PushError(f"The notification service refused it (error {answer.status_code}).")


def encrypt(
    data: bytes,
    public_key: str,
    secret: str,
    *,
    sender: ec.EllipticCurvePrivateKey | None = None,
    salt: bytes | None = None,
) -> bytes:
    """Only the phone with this key can read the result. `sender` and `salt` are for tests."""
    phone = _load_public(public_key)
    sender = sender or ec.generate_private_key(ec.SECP256R1())
    salt = salt or os.urandom(16)
    own = _raw(sender.public_key())
    shared = sender.exchange(ec.ECDH(), phone)
    both = b"WebPush: info\0" + _raw(phone) + own
    base = HKDF(SHA256(), 32, _decode(secret), both).derive(shared)
    content_key = HKDF(SHA256(), 16, salt, b"Content-Encoding: aes128gcm\0").derive(base)
    nonce = HKDF(SHA256(), 12, salt, b"Content-Encoding: nonce\0").derive(base)
    head = salt + _RECORD_SIZE.to_bytes(4) + bytes([len(own)]) + own
    return head + AESGCM(content_key).encrypt(nonce, data + b"\x02", None)


def _load_public(text: str) -> ec.EllipticCurvePublicKey:
    return ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), _decode(text))


def _raw(key: ec.EllipticCurvePublicKey) -> bytes:
    return key.public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)


def _encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _decode(text: str) -> bytes:
    try:
        return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
    except (binascii.Error, ValueError) as error:
        raise ValueError("The phone sent something unexpected.") from error
