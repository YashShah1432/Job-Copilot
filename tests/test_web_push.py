"""Notifications for the phone: encrypted for it alone, and handed to known services only."""

import base64
import json
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx2
import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from fastapi.testclient import TestClient
from pydantic import ValidationError

from job_copilot.core import phone_messages
from job_copilot.core.phone_messages import Kind, Messenger, PhoneMessage, send_to, send_to_all
from job_copilot.core.phones import FILE_NAME, PhoneBook
from job_copilot.core.web_push import KEY_FILE, PushError, PushKey, Subscription, encrypt, send_push
from job_copilot.ui import server
from tests.test_phones import app, connect, laptop, phone  # noqa: F401 - fixtures

ADDRESS = "https://fcm.googleapis.com/fcm/send/abc:123"
NEW_JOBS = PhoneMessage(Kind.JOBS, "2 new jobs suit you", "Data Analyst, Acme", "jobs/waiting")


def encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def decode(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


class Browser:
    """A phone's browser, which can read what was sent to it."""

    def __init__(self, address: str = ADDRESS) -> None:
        self.address = address
        self._key = ec.generate_private_key(ec.SECP256R1())
        self._secret = b"0123456789abcdef"
        self.public = self._key.public_key().public_bytes(
            Encoding.X962, PublicFormat.UncompressedPoint
        )

    def subscription(self) -> dict[str, str]:
        keys = {"public_key": encode(self.public), "secret": encode(self._secret)}
        return {"endpoint": self.address, **keys}

    def read(self, body: bytes) -> dict[str, Any]:
        salt, sender, content = body[:16], body[21:86], body[86:]
        other = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), sender)
        shared = self._key.exchange(ec.ECDH(), other)
        info = b"WebPush: info\0" + self.public + sender
        base = HKDF(SHA256(), 32, self._secret, info).derive(shared)
        key = HKDF(SHA256(), 16, salt, b"Content-Encoding: aes128gcm\0").derive(base)
        nonce = HKDF(SHA256(), 12, salt, b"Content-Encoding: nonce\0").derive(base)
        text = AESGCM(key).decrypt(nonce, content, None)
        assert text.endswith(b"\x02")
        about: dict[str, Any] = json.loads(text[:-1])
        return about


class Service:
    """Google's service, which takes notifications or answers with an error."""

    def __init__(self) -> None:
        self.requests: list[httpx2.Request] = []
        self.answers: list[int | Exception] = []

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        answer = self.answers.pop(0) if self.answers else 201
        if isinstance(answer, Exception):
            raise answer
        return httpx2.Response(answer)


@pytest.fixture
def service(monkeypatch: pytest.MonkeyPatch) -> Service:
    service, client = Service(), httpx2.Client
    make: Callable[..., httpx2.Client] = lambda **_: client(  # noqa: E731
        transport=httpx2.MockTransport(service)
    )
    monkeypatch.setattr(httpx2, "Client", make)
    monkeypatch.setattr(phone_messages, "_PAUSES", (0, 0, 0))
    monkeypatch.setattr(phone_messages, "send_to", send_to)
    monkeypatch.setattr(server, "send_to", send_to)
    return service


def test_the_encryption_is_the_one_of_the_standard() -> None:
    """The worked example in RFC 8291, section 5."""
    sender = ec.derive_private_key(
        int.from_bytes(decode("yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw")), ec.SECP256R1()
    )
    result = encrypt(
        b"When I grow up, I want to be a watermelon",
        "BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4",
        "BTBZMqHH6r4Tts7J_aSIgg",
        sender=sender,
        salt=decode("DGv6ra1nlYgDCS1FRnbzlw"),
    )
    assert encode(result) == (
        "DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLocInmY"
        "WAmS6TlzAC8wEqKK6PBru3jl7A_yl95bQpu6cVPTpK4Mqgkf1CXztLVBSt2Ks3oZwbuwXPXLWyouBWLVWGNWQexS"
        "gSxsj_Qulcy4a-fN"
    )


def test_the_service_learns_nothing_but_that_there_is_one(tmp_path: Path, service: Service) -> None:
    browser, key = Browser(), PushKey.of(tmp_path)
    with httpx2.Client(transport=httpx2.MockTransport(service)) as http:
        subscription = Subscription(**browser.subscription())
        send_push(http, key, subscription, NEW_JOBS.data(), urgency="high", topic="jobs")
    [request] = service.requests
    assert browser.read(request.content)["title"] == "2 new jobs suit you"
    everything = str(request.headers) + str(request.url) + repr(request.content)
    assert "Acme" not in everything
    assert "@" not in str(request.headers)  # no address of the user
    assert len(request.headers["Topic"]) == 32
    # It proves that it comes from here, to this service, and for half a day only.
    proof, public = request.headers["Authorization"].removeprefix("vapid t=").split(", k=")
    head, about, signature = proof.split(".")
    assert json.loads(decode(about)).keys() == {"aud", "exp"}
    assert json.loads(decode(about))["aud"] == "https://fcm.googleapis.com"
    raw = decode(signature)
    signed = encode_dss_signature(int.from_bytes(raw[:32]), int.from_bytes(raw[32:]))
    own = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), decode(public))
    own.verify(signed, f"{head}.{about}".encode(), ec.ECDSA(SHA256()))


def test_the_key_stays_the_same_and_is_encrypted(tmp_path: Path) -> None:
    key = PushKey.of(tmp_path)
    assert PushKey.of(tmp_path).public == key.public
    (tmp_path / KEY_FILE).write_bytes(b"damaged")
    with pytest.raises(PushError, match="cannot be read"):
        PushKey.of(tmp_path)
    assert (tmp_path / KEY_FILE).read_bytes() == b"damaged"


@pytest.mark.parametrize(
    "address",
    [
        "http://fcm.googleapis.com/x",
        "https://127.0.0.1/x",
        "https://fcm.googleapis.com.evil.example/x",
        "https://evilgoogleapis.com/x",
        "https://fcm.googleapis.com:8443/x",
        "https://user@fcm.googleapis.com/x",
        "file:///c:/windows",
    ],
)
def test_a_phone_cannot_make_the_laptop_call_other_addresses(address: str) -> None:
    with pytest.raises(ValidationError):
        Subscription(**Browser(address).subscription())


def test_a_phone_is_told_what_it_wants_to_hear(
    app: Any,  # noqa: F811
    phone: TestClient,  # noqa: F811
    laptop: TestClient,  # noqa: F811
    service: Service,
    tmp_path: Path,
) -> None:
    browser = Browser()
    connect(app, phone)
    assert phone.get("/api/notifications").json()["on"] is False
    assert phone.post("/api/notifications/test").status_code == 422
    told = phone.put(
        "/api/notifications", json={"push": browser.subscription(), "quiet_about": ["jobs"]}
    ).json()
    assert told["on"] is True
    assert [kind["name"] for kind in told["kinds"] if not kind["wanted"]] == ["jobs"]
    assert phone.post("/api/notifications/test").json() == {"sent": True}
    assert browser.read(service.requests[0].content)["title"] == "Notifications work"
    book = app.state.phones
    assert send_to_all(tmp_path, NEW_JOBS, book) == []
    assert len(service.requests) == 1
    # A new address, as the browser gets now and then, keeps what the user chose.
    phone.put("/api/notifications", json={"push": Browser(ADDRESS + "4").subscription()})
    assert book.all()[0].quiet_about == ["jobs"]
    # The laptop shows that they are on, but not where they go.
    listed = laptop.get("/api/phones").json()["phones"][0]
    assert listed["is_told"] is True
    assert ADDRESS not in json.dumps(listed)
    assert phone.delete("/api/notifications").json() == {"on": False}
    send_to_all(tmp_path, PhoneMessage(Kind.LIMIT, "Limit", "Reached"), book)
    assert len(service.requests) == 1


def test_only_a_phone_has_notifications(laptop: TestClient) -> None:  # noqa: F811
    assert laptop.get("/api/notifications").status_code == 403


def told(tmp_path: Path) -> PhoneBook:
    book = PhoneBook(tmp_path)
    pixel, _ = book.pair(book.invite(), "Pixel")
    book.set_push(pixel.id, Subscription(**Browser().subscription()))
    return book


def test_a_lost_connection_is_tried_again(tmp_path: Path, service: Service) -> None:
    service.answers = [httpx2.ConnectError("offline"), 503, 201]
    assert send_to_all(tmp_path, NEW_JOBS, told(tmp_path)) == []
    assert len(service.requests) == 3
    service.answers = [500, 500, 500, 201]
    assert send_to_all(tmp_path, NEW_JOBS, told(tmp_path)) == []  # given up, without an error


def test_a_phone_that_takes_none_any_more_is_left_alone(tmp_path: Path, service: Service) -> None:
    book = told(tmp_path)
    service.answers = [410]
    messenger = Messenger(tmp_path, book)
    messenger.send(NEW_JOBS)
    wait_until(lambda: book.all()[0].push is None)
    messenger.send(NEW_JOBS)
    assert len(service.requests) == 1
    assert "endpoint" not in (tmp_path / FILE_NAME).read_text(encoding="utf-8")


def wait_until(is_so: Callable[[], bool], seconds: float = 5) -> None:
    deadline = time.monotonic() + seconds
    while not is_so():
        assert time.monotonic() < deadline
        time.sleep(0.01)


def test_a_long_text_is_cut_between_words() -> None:
    message = PhoneMessage(Kind.QUESTION, "T" * 300, "word \n " * 200)
    about = json.loads(message.data())
    assert len(about["title"]) <= 80
    assert about["text"].endswith("word\u2026")
    assert len(about["text"]) <= 220
