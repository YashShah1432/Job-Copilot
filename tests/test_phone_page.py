"""The dashboard on a phone: over HTTPS, under the laptop's own address, as Tailscale serves it."""

import contextlib
import socket
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import closing
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx2
import pytest
import uvicorn
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from playwright.sync_api import Browser, Page, expect

from job_copilot.core import phone_lock
from job_copilot.core.phone_messages import Kind, PhoneMessage
from job_copilot.ui import server
from job_copilot.ui.server import create_app
from tests.test_dashboard import data_dir  # noqa: F401 - fixture

HOST = "laptop.tail1234.ts.net"
FAR = f"https://{HOST}"
PAGES = ["today", "jobs", "insights", "costs", "resume", "answers", "accounts", "phone", "settings"]


@dataclass
class Laptop:
    """JobCopilot behind a stand-in for Tailscale, which can go away and come back."""

    folder: Path
    port: int
    app: Any = field(default_factory=lambda: create_app("launch"))
    _server: uvicorn.Server | None = None
    _thread: threading.Thread | None = None

    def start(self) -> None:
        config = uvicorn.Config(
            self.app,
            port=self.port,
            log_level="critical",
            ssl_keyfile=self.folder / "key.pem",
            ssl_certfile=self.folder / "cert.pem",
            timeout_graceful_shutdown=1,
        )
        self._server = uvicorn.Server(config)
        self._thread = threading.Thread(target=self._server.run, daemon=True)
        self._thread.start()
        while not self._server.started:
            time.sleep(0.02)

    def stop(self) -> None:
        if self._server and self._thread:
            self._server.should_exit = True
            self._thread.join(5)

    def invite(self) -> str:
        return f"{FAR}/pair#{self.app.state.phones.invite()}"


@pytest.fixture(scope="module")
def certificate(tmp_path_factory: pytest.TempPathFactory) -> Path:
    folder = tmp_path_factory.mktemp("certificate")
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, HOST)])
    now = datetime.now(UTC)
    made = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(HOST)]), critical=False)
        .sign(key, hashes.SHA256())
    )
    (folder / "cert.pem").write_bytes(made.public_bytes(serialization.Encoding.PEM))
    (folder / "key.pem").write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    return folder


@pytest.fixture
def laptop(data_dir: Path, certificate: Path) -> Iterator[Laptop]:  # noqa: F811
    with closing(socket.socket()) as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    laptop = Laptop(certificate, port)
    laptop.app.state.phones.set_host(HOST)
    laptop.start()
    yield laptop
    laptop.stop()


@pytest.fixture
def open_phone(
    laptop: Laptop, browser: Browser, request: pytest.FixtureRequest
) -> Iterator[Callable[..., Page]]:
    # The smaller Chromium that tests use otherwise shows no notifications.
    is_full = request.node.get_closest_marker("full_chromium")
    chrome = browser.browser_type.launch(
        channel="chromium" if is_full else None,
        args=[
            f"--host-resolver-rules=MAP {HOST}:443 127.0.0.1:{laptop.port}",
            "--ignore-certificate-errors",
        ],
    )

    def open_phone(width: int = 412, height: int = 870) -> Page:
        context = chrome.new_context(
            viewport={"width": width, "height": height},
            is_mobile=True,
            has_touch=True,
            reduced_motion="reduce",
        )
        context.set_default_timeout(10_000)
        return context.new_page()

    yield open_phone
    chrome.close()


def connect(laptop: Laptop, page: Page) -> None:
    page.goto(laptop.invite())
    page.get_by_role("button", name="Connect").click()
    expect(page.locator("nav")).to_be_visible()


def test_a_phone_connects_by_opening_the_code(
    laptop: Laptop, open_phone: Callable[..., Page]
) -> None:
    page = open_phone()
    page.goto(FAR)
    expect(page.get_by_text("press Connect a phone")).to_be_visible()
    page.goto(laptop.invite())
    page.wait_for_url(f"{FAR}/pair")  # the code is gone from the address
    page.get_by_label("Name of this phone").fill("Pixel")
    page.get_by_role("button", name="Connect").click()
    expect(page.get_by_text("This phone is connected to your laptop")).to_be_visible()
    assert [phone.name for phone in laptop.app.state.phones.all()] == ["Pixel"]
    # Once the user removes it on the laptop, it is out by itself.
    laptop.app.state.phones.remove(laptop.app.state.phones.all()[0].id)
    expect(page.get_by_role("heading", name="Connect this phone")).to_be_visible()


@pytest.mark.parametrize("width", [360, 412])
def test_every_page_fits_the_phone(
    laptop: Laptop, open_phone: Callable[..., Page], width: int
) -> None:
    page = open_phone(width, 740)
    problems: list[str] = []
    page.on("pageerror", lambda error: problems.append(str(error)))
    page.on("console", lambda m: problems.append(m.text) if m.type == "error" else None)
    connect(laptop, page)
    for name in PAGES:
        page.goto(f"{FAR}/#{name}")
        expect(page.locator("main")).not_to_have_attribute("aria-busy", "true")
        expect(page.locator("main h1")).to_be_visible()
        wide = "document.body.scrollWidth - document.body.clientWidth"
        assert page.evaluate(wide) <= 0, name
        bar = page.locator("#bar").bounding_box()
        assert bar, name
        assert bar["y"] + bar["height"] <= 740, name
    assert problems == []
    # Four pages are in the bar, and the others are behind More.
    page.get_by_role("button", name="More").click()
    page.get_by_role("link", name="Settings").click()
    expect(page.get_by_role("heading", name="Settings", level=1)).to_be_visible()
    expect(page.locator("#menu")).to_be_hidden()


def test_secrets_are_not_asked_for_on_the_phone(
    laptop: Laptop, open_phone: Callable[..., Page]
) -> None:
    page = open_phone()
    connect(laptop, page)
    page.goto(f"{FAR}/#accounts")
    expect(page.get_by_text("can only be changed on the laptop").first).to_be_visible()
    expect(page.locator("main input[type=password]")).to_have_count(0)


def test_a_job_covers_the_list_until_the_phone_goes_back(
    laptop: Laptop, open_phone: Callable[..., Page]
) -> None:
    page = open_phone()
    connect(laptop, page)
    page.goto(f"{FAR}/#jobs/all")
    first = page.locator(".list .job").first
    expect(first).to_be_visible()
    expect(page.locator(".detail h2")).to_be_hidden()
    first.click()
    expect(page.locator(".detail h2")).to_be_visible()
    expect(first).to_be_hidden()
    page.go_back()
    expect(first).to_be_visible()
    first.click()
    page.get_by_role("button", name="Back to the list").click()
    expect(first).to_be_visible()


def test_a_change_on_the_laptop_shows_on_the_phone(
    laptop: Laptop, open_phone: Callable[..., Page]
) -> None:
    page = open_phone()
    connect(laptop, page)
    page.goto(f"{FAR}/#jobs/all")
    expect(page.locator(".list .job", has_text="Skipped")).to_have_count(0)
    with _other_device(laptop) as other:
        other.post("/api/jobs/1/decision", json={"decision": "skip"}).raise_for_status()
        expect(page.locator(".list .job", has_text="Skipped")).to_have_count(1)
        # What the user is typing is not thrown away.
        page.goto(f"{FAR}/#resume")
        points = page.locator("main textarea").first
        points.fill("Something new")
        other.post("/api/jobs/1/decision", json={"decision": "retry"}).raise_for_status()
        expect(page.get_by_text("changed on your other device")).to_be_visible()
        expect(points).to_have_value("Something new")
        page.get_by_role("button", name="Show the changes").click()
        expect(points).not_to_have_value("Something new")


@contextlib.contextmanager
def _other_device(laptop: Laptop) -> Iterator[httpx2.Client]:
    _, secret = laptop.app.state.phones.pair(laptop.app.state.phones.invite(), "Tablet")
    with httpx2.Client(
        base_url=f"https://127.0.0.1:{laptop.port}",
        headers={"Host": HOST, "Origin": FAR, "Cookie": f"__Host-jobcopilot-phone={secret}"},
        verify=False,  # noqa: S501 - our own certificate on this computer
        trust_env=False,
    ) as client:
        yield client


def test_the_phone_says_when_the_laptop_is_away(
    laptop: Laptop, open_phone: Callable[..., Page]
) -> None:
    page = open_phone()
    connect(laptop, page)
    page.evaluate("navigator.serviceWorker.ready.then(() => true)")
    laptop.stop()
    expect(page.locator("#offline")).to_contain_text("Your laptop does not answer", timeout=25_000)
    page.reload()
    expect(page.get_by_role("heading", name="Your laptop does not answer")).to_be_visible()
    laptop.start()
    page.get_by_role("button", name="Try again").click()
    expect(page.locator("nav")).to_be_visible()


def test_chrome_can_put_it_on_the_home_screen(
    laptop: Laptop, open_phone: Callable[..., Page]
) -> None:
    page = open_phone()
    connect(laptop, page)
    session = page.context.new_cdp_session(page)
    problems = session.send("Page.getInstallabilityErrors")["installabilityErrors"]
    # A window that leaves nothing behind can install nothing. Nothing else may be wrong.
    assert [p["errorId"] for p in problems if p["errorId"] != "in-incognito"] == []


# Google's service is not reached from here, so a stand-in gives this phone its address.
_SUBSCRIBE = """(() => {
  let current = null;
  PushManager.prototype.getSubscription = async () => current;
  PushManager.prototype.subscribe = async function ({ applicationServerKey }) {
    const pair = await crypto.subtle.generateKey({ name: "ECDH", namedCurve: "P-256" }, true, ["deriveBits"]);
    const own = await crypto.subtle.exportKey("raw", pair.publicKey);
    current = {
      endpoint: "https://fcm.googleapis.com/fcm/send/test", options: { applicationServerKey },
      getKey: (name) => name === "auth" ? new Uint8Array(16).buffer : own,
      unsubscribe: async () => { current = null; return true; },
    };
    return current;
  };
})()"""  # noqa: E501


@pytest.mark.full_chromium
def test_notifications_are_switched_on_and_shown(
    laptop: Laptop, open_phone: Callable[..., Page], monkeypatch: pytest.MonkeyPatch
) -> None:
    sent: list[str] = []
    monkeypatch.setattr(server, "send_to", lambda _, phone, message: sent.append(message.title))
    page = open_phone()
    page.context.grant_permissions(["notifications"], origin=FAR)
    page.add_init_script(_SUBSCRIBE)
    connect(laptop, page)
    page.goto(f"{FAR}/#phone")
    page.get_by_role("button", name="Switch notifications on").click()
    page.get_by_role("button", name="Send a test").click()
    expect(page.get_by_text("It should appear in a few seconds")).to_be_visible()
    assert sent == ["Notifications work"]
    page.get_by_label("The AI limit for today is reached").uncheck()
    expect(page.get_by_label("The AI limit for today is reached")).to_be_enabled()
    page.wait_for_timeout(300)
    [phone] = laptop.app.state.phones.all()
    assert phone.push
    assert phone.quiet_about == ["limit"]

    # What arrives is shown, and is gone once nothing is asked any more.
    page.goto(f"{FAR}/#jobs/all")
    session = page.context.new_cdp_session(page)
    found: list[str] = []
    session.on(
        "ServiceWorker.workerRegistrationUpdated",
        lambda e: found.extend(r["registrationId"] for r in e["registrations"]),
    )
    session.send("ServiceWorker.enable")
    page.wait_for_timeout(300)
    message = PhoneMessage(Kind.JOBS, "2 new jobs suit you", "Data Analyst, Acme", "jobs/waiting")
    session.send(
        "ServiceWorker.deliverPushMessage",
        {"origin": FAR, "registrationId": found[0], "data": message.data().decode()},
    )
    shown = """async () => (await (await navigator.serviceWorker.ready).getNotifications())
        .map((n) => [n.title, n.body, n.data.page])"""
    page.wait_for_timeout(500)
    assert page.evaluate(shown) == [["2 new jobs suit you", "Data Analyst, Acme", "jobs/waiting"]]

    page.goto(f"{FAR}/#phone")
    page.get_by_role("button", name="Switch off").click()
    expect(page.get_by_role("button", name="Switch notifications on")).to_be_visible()
    assert laptop.app.state.phones.all()[0].push is None


@pytest.fixture
def recognises(open_phone: Callable[..., Page]) -> tuple[Page, Callable[[bool], None]]:
    """A phone with a fingerprint reader, and a way to say whether it knows the finger."""
    page = open_phone()
    session = page.context.new_cdp_session(page)
    session.send("WebAuthn.enable")
    reader = session.send(
        "WebAuthn.addVirtualAuthenticator",
        {
            "options": {
                "protocol": "ctap2",
                "transport": "internal",
                "hasUserVerification": True,
                "isUserVerified": True,
                "automaticPresenceSimulation": True,
            }
        },
    )["authenticatorId"]

    def know(finger: bool) -> None:
        session.send(
            "WebAuthn.setUserVerified", {"authenticatorId": reader, "isUserVerified": finger}
        )

    return page, know


def test_the_phone_is_locked_with_a_fingerprint(
    laptop: Laptop,
    recognises: tuple[Page, Callable[[bool], None]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    page, know = recognises
    connect(laptop, page)
    page.get_by_role("button", name="Switch the lock on").click()
    expect(page.get_by_role("button", name="Switch the lock off")).to_be_visible()
    [phone] = laptop.app.state.phones.all()
    assert phone.has_lock

    # Nobody used it for a while, and then a stranger picks it up.
    know(False)
    monkeypatch.setattr(phone_lock, "UNUSED_SECONDS", -1)
    locked = page.get_by_role("dialog", name="JobCopilot is locked")
    expect(locked).to_be_visible()
    expect(locked).to_contain_text("You were not recognised")
    monkeypatch.undo()
    page.reload()
    expect(locked).to_contain_text("You were not recognised")
    expect(page.locator("main h1")).to_have_count(0)  # nothing of the page was sent
    page.keyboard.press("Escape")
    expect(locked).to_be_visible()

    know(True)
    locked.get_by_role("button", name="Unlock").click()
    expect(locked).to_have_count(0)
    expect(page.locator("main h1")).to_be_visible()
    page.get_by_role("button", name="Switch the lock off").click()
    expect(page.get_by_role("button", name="Switch the lock on")).to_be_visible()
    assert not laptop.app.state.phones.all()[0].has_lock
