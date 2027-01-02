"""Phones that open the dashboard from afar: who is let in, and what they may do."""

import json
import re
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from job_copilot.core.phones import CODE_SECONDS, FILE_NAME, MAX_PHONES, PairingError, PhoneBook
from job_copilot.ui import server
from job_copilot.ui.api import laptop_router, router
from job_copilot.ui.server import PHONE_COOKIE, create_app

LAPTOP = "http://127.0.0.1"
HOST = "laptop.tail1234.ts.net"
FAR = f"https://{HOST}"


@pytest.fixture
def app(tmp_path: Path) -> Any:
    PhoneBook(tmp_path).set_host(HOST)
    return create_app("launch")


@pytest.fixture
def laptop(app: Any) -> TestClient:
    client = TestClient(app, base_url=LAPTOP, headers={"Origin": LAPTOP})
    client.get("/", params={"token": "launch"})
    return client


@pytest.fixture
def phone(app: Any) -> TestClient:
    return TestClient(app, base_url=FAR, headers={"Origin": FAR})


def connect(app: Any, phone: TestClient, name: str = "Pixel") -> None:
    code = app.state.phones.invite()
    assert phone.post("/api/pair", json={"code": code, "name": name}).json() == {"name": name}


def test_a_phone_is_let_in_with_a_code_from_the_laptop(
    app: Any, laptop: TestClient, phone: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    told: list[str] = []
    monkeypatch.setattr(server, "notify", lambda title, text: told.append(text))
    assert phone.get("/api/overview").status_code == 401
    assert "Connect this phone" in phone.get("/").text
    picture = laptop.post("/api/phones/invite").json()["picture"]
    assert picture.startswith("data:image/svg+xml")
    code = app.state.phones._code[0]
    response = phone.post("/api/pair", json={"code": code, "name": " My\nphone "})
    cookie = response.headers["set-cookie"].lower()
    for part in ("__host-", "secure", "httponly", "samesite=strict", "path=/"):
        assert part in cookie
    assert phone.get("/api/overview").status_code == 200
    assert 'data-device="phone"' in phone.get("/").text
    assert told == ["My phone can now open JobCopilot."]
    secret = phone.cookies[PHONE_COOKIE]
    assert secret not in (tmp_path / FILE_NAME).read_text(encoding="utf-8")
    listed = laptop.get("/api/phones").json()
    assert [p["name"] for p in listed["phones"]] == ["My phone"]
    assert "secret_hash" not in json.dumps(listed)
    # It stays connected when JobCopilot starts again.
    later = TestClient(create_app(), base_url=FAR, cookies={PHONE_COOKIE: secret})
    assert later.get("/api/overview").status_code == 200


def test_a_code_works_once_and_not_for_long(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    book = PhoneBook(tmp_path)
    for wrong in ("", "guess"):
        with pytest.raises(PairingError):
            book.pair(wrong, "Pixel")
    first, second = book.invite(), book.invite()
    with pytest.raises(PairingError, match="no longer valid"):
        book.pair(first, "Pixel")
    book.pair(second, "Pixel")
    with pytest.raises(PairingError):
        book.pair(second, "Pixel")
    late = book.invite()
    now = time.monotonic()
    monkeypatch.setattr(time, "monotonic", lambda: now + CODE_SECONDS + 1)
    with pytest.raises(PairingError):
        book.pair(late, "Pixel")
    assert len(book.all()) == 1


def test_a_removed_phone_is_out_at_once(app: Any, laptop: TestClient, phone: TestClient) -> None:
    connect(app, phone)
    other = TestClient(app, base_url=FAR, headers={"Origin": FAR})
    connect(app, other, "Tablet")
    wanted = laptop.get("/api/phones").json()["phones"][0]["id"]
    left = laptop.delete(f"/api/phones/{wanted}").json()["phones"]
    assert [p["name"] for p in left] == ["Tablet"]
    assert phone.get("/api/overview").status_code == 401
    assert other.get("/api/overview").status_code == 200
    assert laptop.delete(f"/api/phones/{wanted}").status_code == 404


def test_only_a_few_phones_can_be_connected(tmp_path: Path) -> None:
    book = PhoneBook(tmp_path)
    for number in range(MAX_PHONES):
        book.pair(book.invite(), f"Phone {number}")
    with pytest.raises(PairingError, match="Remove one"):
        book.pair(book.invite(), "One more")


def test_a_phone_is_seen_without_writing_all_the_time(tmp_path: Path) -> None:
    book = PhoneBook(tmp_path)
    _, secret = book.pair(book.invite(), "Pixel")
    before = (tmp_path / FILE_NAME).stat().st_mtime_ns
    assert book.find(secret)
    assert (tmp_path / FILE_NAME).stat().st_mtime_ns == before
    book._file.phones[0].seen_at = datetime.now(UTC) - timedelta(hours=2)
    found = book.find(secret)
    assert found and datetime.now(UTC) - found.seen_at < timedelta(minutes=1)


def test_a_damaged_file_lets_nobody_in(tmp_path: Path) -> None:
    (tmp_path / FILE_NAME).write_text('{"phones": 1}', encoding="utf-8")
    book = PhoneBook(tmp_path)
    assert book.host == ""
    assert book.all() == []
    assert book.find("") is None


@pytest.mark.parametrize("host", ["evil.example", "127.0.0.1.evil.example", f"{HOST}:8443", ""])
def test_other_names_are_refused(app: Any, host: str) -> None:
    client = TestClient(app, base_url=LAPTOP, headers={"Host": host})
    for path in ("/", "/api/health", "/static/app.js"):
        assert client.get(path).status_code == 400


def test_nobody_gets_in_from_afar_until_the_user_wants_it(tmp_path: Path) -> None:
    client = TestClient(create_app("launch"), base_url=FAR)
    assert client.get("/").status_code == 400


def test_the_ways_of_laptop_and_phone_do_not_mix(app: Any, phone: TestClient) -> None:
    # Neither the address that opens the window nor its cookie is worth anything from afar.
    assert "Connect this phone" in phone.get("/", params={"token": "launch"}).text
    window = TestClient(app, base_url=LAPTOP)
    window.get("/", params={"token": "launch"})
    thief = TestClient(app, base_url=FAR, cookies=dict(window.cookies))
    assert thief.get("/api/overview").status_code == 401
    connect(app, phone)
    secret = phone.cookies[PHONE_COOKIE]
    stranger = TestClient(app, base_url=LAPTOP, cookies={PHONE_COOKIE: secret})
    assert stranger.get("/api/overview").status_code == 401


@pytest.mark.parametrize("origin", ["https://evil.example", f"http://{HOST}", LAPTOP, "null", ""])
def test_other_pages_cannot_press_buttons_on_the_phone(
    app: Any, phone: TestClient, origin: str
) -> None:
    connect(app, phone)
    answer = phone.post("/api/run", json={"task": "search"}, headers={"Origin": origin})
    assert answer.status_code == 403
    assert app.state.runner.snapshot()["state"] == "IDLE"


def test_secrets_and_pairing_stay_on_the_laptop(app: Any, phone: TestClient) -> None:
    connect(app, phone)
    kept = {
        ("DELETE", "/api/ai/keys/{provider}"),
        ("DELETE", "/api/phones/{phone_id}"),
        ("DELETE", "/api/site-login"),
        ("GET", "/api/phones"),
        ("POST", "/api/ai/keys/{provider}"),
        ("POST", "/api/end"),
        ("POST", "/api/gmail"),
        ("POST", "/api/phones/invite"),
        ("POST", "/api/restart"),
        ("PUT", "/api/background"),
        ("PUT", "/api/phones/way"),
        ("PUT", "/api/site-login"),
    }
    routes = [route for route in laptop_router.routes if isinstance(route, APIRoute)]
    assert {(method, route.path) for route in routes for method in route.methods or ()} == kept
    for method, path in kept:
        answer = phone.request(method, re.sub(r"{\w+}", "groq", path), json={})
        assert answer.status_code == 403, path
        assert "on the laptop" in answer.json()["detail"]


def test_a_new_route_is_opened_to_phones_on_purpose() -> None:
    """Count up only after asking whether somebody with the user's phone should be able to do it."""
    routes = [route for route in router.routes if isinstance(route, APIRoute)]
    writes = [route.path for route in routes if (route.methods or set()) - {"GET"}]
    assert not [path for path in writes if re.search("key|login|gmail|phone|password", path)]
    assert len(writes) == 26
