"""The lock on the phone, with a stand-in for the phone's hardware."""

import hashlib
import json
import time
from pathlib import Path
from typing import Any

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient

from job_copilot.core.phone_lock import (
    LONGEST_SECONDS,
    UNUSED_SECONDS,
    LockError,
    PhoneLocks,
    encode,
)
from job_copilot.core.phones import PhoneBook
from job_copilot.ui.server import create_app

HOST = "laptop.tail1234.ts.net"


class Hardware:
    """Signs like a phone does, and can be told to cheat in one thing at a time."""

    def __init__(self, curve: ec.EllipticCurve | None = None) -> None:
        self.key = ec.generate_private_key(curve or ec.SECP256R1())
        kind = serialization.PublicFormat.SubjectPublicKeyInfo
        self.public = encode(self.key.public_key().public_bytes(serialization.Encoding.DER, kind))

    def answer(
        self,
        challenge: str,
        action: str = "webauthn.get",
        origin: str = f"https://{HOST}",
        host: str = HOST,
        flags: int = 0x05,
    ) -> dict[str, str]:
        about = json.dumps({"type": action, "challenge": challenge, "origin": origin}).encode()
        device = hashlib.sha256(host.encode()).digest() + bytes([flags]) + bytes(4)
        signed = device + hashlib.sha256(about).digest()
        signature = self.key.sign(signed, ec.ECDSA(hashes.SHA256()))
        return {
            "client_data": encode(about),
            "device_data": encode(device),
            "signature": encode(signature),
        }


def unlock(locks: PhoneLocks, phone: Hardware, **cheat: Any) -> None:
    proof = phone.answer(**{"challenge": locks.challenge("p1"), **cheat})
    locks.unlock("p1", HOST, phone.public, **proof)


def test_it_opens_for_its_owner_until_it_was_not_used(monkeypatch: pytest.MonkeyPatch) -> None:
    now = time.monotonic()
    monkeypatch.setattr(time, "monotonic", lambda: now)
    locks, phone = PhoneLocks(), Hardware()
    assert not locks.is_open("p1")
    unlock(locks, phone)
    assert not locks.is_open("p2")
    for _ in range(3):  # each use counts anew
        now += UNUSED_SECONDS - 1
        assert locks.is_open("p1")
    now += UNUSED_SECONDS + 1
    assert not locks.is_open("p1")
    unlock(locks, phone)
    until = now + LONGEST_SECONDS
    while now < until:
        assert locks.is_open("p1")
        now += UNUSED_SECONDS - 1
    assert not locks.is_open("p1")  # even if it was used all the time


@pytest.mark.parametrize(
    "cheat",
    [
        {"challenge": "another"},
        {"action": "webauthn.create"},
        {"origin": "https://evil.example"},
        {"host": "evil.example"},
        {"flags": 0x01},  # somebody touched it, but the phone did not recognise them
        {"flags": 0x04},
    ],
)
def test_a_wrong_answer_leaves_it_locked(cheat: dict[str, Any]) -> None:
    locks = PhoneLocks()
    with pytest.raises(LockError):
        unlock(locks, Hardware(), **cheat)
    assert not locks.is_open("p1")


def test_an_answer_works_once_and_only_with_the_right_key() -> None:
    locks, phone = PhoneLocks(), Hardware()
    proof = phone.answer(locks.challenge("p1"))
    with pytest.raises(LockError, match="not the lock"):
        locks.unlock("p1", HOST, Hardware().public, **proof)
    with pytest.raises(LockError, match="too long"):
        locks.unlock("p1", HOST, phone.public, **proof)
    with pytest.raises(LockError, match="unexpected"):
        locks.unlock("p1", HOST, phone.public, "é", "!", "")
    assert not locks.is_open("p1")


def test_a_late_answer_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    locks, phone = PhoneLocks(), Hardware()
    proof = phone.answer(locks.challenge("p1"))
    later = time.monotonic() + 121
    monkeypatch.setattr(time, "monotonic", lambda: later)
    with pytest.raises(LockError, match="too long"):
        locks.unlock("p1", HOST, phone.public, **proof)


def test_only_keys_that_can_be_checked_are_kept() -> None:
    for public in ("", encode(b"no key"), Hardware(ec.SECP384R1()).public):
        locks = PhoneLocks()
        proof = Hardware().answer(locks.challenge("p1"), action="webauthn.create")
        with pytest.raises(LockError, match="kind of key"):
            locks.check_new_key("p1", HOST, public, proof["client_data"], proof["device_data"])
        assert not locks.is_open("p1")


def test_a_locked_phone_gets_nothing(tmp_path: Path) -> None:
    PhoneBook(tmp_path).set_host(HOST)
    app = create_app()
    far = f"https://{HOST}"
    client = TestClient(app, base_url=far, headers={"Origin": far})
    client.post("/api/pair", json={"code": app.state.phones.invite(), "name": "Pixel"})
    hardware = Hardware()

    def proof(action: str = "webauthn.get") -> dict[str, str]:
        return hardware.answer(client.get("/api/unlock").json()["challenge"], action)

    made = proof("webauthn.create")
    del made["signature"]
    new = {"key_id": "k1", "public_key": hardware.public} | made
    assert client.put("/api/phone-lock", json=new).json() == {"has_lock": True}
    assert client.get("/api/overview").status_code == 200

    # JobCopilot starts again, which locks it.
    later = TestClient(create_app(), base_url=far, headers={"Origin": far}, cookies=client.cookies)
    client = later
    for method, path in [
        ("GET", "/api/overview"),
        ("GET", "/api/run"),
        ("GET", "/api/resume.pdf"),
        ("GET", "/api/jobs/export"),
        ("POST", "/api/run"),
        ("PUT", "/api/phone-lock"),
        ("DELETE", "/api/phone-lock"),
    ]:
        assert client.request(method, path).status_code == 423, path
    assert client.get("/api/unlock").json()["key_id"] == "k1"
    assert client.post("/api/unlock", json=proof()).json() == {"open": True}
    assert client.get("/api/overview").status_code == 200
    # An open phone in the wrong hands cannot switch the lock off or put another one there.
    wrong = Hardware().answer(client.get("/api/unlock").json()["challenge"])
    assert client.request("DELETE", "/api/phone-lock", json=wrong).status_code == 422
    assert client.put("/api/phone-lock", json=new).status_code == 422
    assert client.request("DELETE", "/api/phone-lock", json=proof()).status_code == 200
    assert client.get("/api/unlock").json()["key_id"] == ""
