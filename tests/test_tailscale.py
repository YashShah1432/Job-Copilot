"""The way from the phone to the laptop, with a stand-in for Tailscale's own program."""

import json
import subprocess
import threading
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from playwright.sync_api import Browser, expect

from job_copilot.core import tailscale
from job_copilot.core.phones import PhoneBook
from job_copilot.core.tailscale import (
    ConsentNeededError,
    TailscaleError,
    close_way,
    look,
    open_way,
)
from job_copilot.ui import server
from job_copilot.ui.runs import Runner
from job_copilot.ui.server import create_app
from tests.test_dashboard import address, data_dir  # noqa: F401 - fixtures

ADDRESS = "http://127.0.0.1:8765"
HOST = "laptop.tail1234.ts.net"


class Program:
    """Answers like tailscale.exe, as its documentation describes."""

    def __init__(self) -> None:
        self.state = "Running"
        self.allows_https = True
        self.target: str | None = None
        self.is_public = False
        self.log: list[str] = []

    def __call__(self, *arguments: str) -> subprocess.CompletedProcess[str]:
        self.log.append(" ".join(arguments))
        code, said, problem = 0, "", ""
        match arguments:
            case ("status", "--json"):
                name = f"{HOST}." if self.state == "Running" else ""
                said = json.dumps({"BackendState": self.state, "Self": {"DNSName": name}})
            case ("serve", "status", "--json"):
                place = f"{HOST}:443"
                web = {place: {"Handlers": {"/": {"Proxy": self.target}}}} if self.target else {}
                said = json.dumps({"Web": web, "AllowFunnel": {place: self.is_public}})
            case ("serve", "--bg", "--https=443", target):
                if self.allows_https:
                    self.target = target
                else:
                    code = 1
                    said = "To enable, visit:\n\n\thttps://login.tailscale.com/f/serve?node=n1\n"
            case ("serve", "--https=443", "off"):
                self.target = None
            case _:
                raise AssertionError(arguments)
        return subprocess.CompletedProcess(arguments, code, said, problem)


@pytest.fixture
def program(monkeypatch: pytest.MonkeyPatch) -> Program:
    program = Program()
    monkeypatch.setattr(tailscale, "_program", lambda: Path("tailscale.exe"))
    monkeypatch.setattr(tailscale, "_run", program)
    return program


def test_the_way_is_opened_and_closed(program: Program) -> None:
    assert look(ADDRESS) == tailscale.Way("off", HOST)
    assert open_way(ADDRESS) == HOST
    assert look(ADDRESS).state == "on"
    assert open_way(ADDRESS) == HOST  # twice does no harm
    assert sum("--bg" in line for line in program.log) == 1
    close_way(ADDRESS)
    assert program.target is None
    close_way(ADDRESS)
    assert not any("funnel" in line for line in program.log)


def test_what_the_user_has_to_do_first_is_said(
    program: Program, monkeypatch: pytest.MonkeyPatch
) -> None:
    program.state = "NeedsLogin"
    assert look(ADDRESS).state == "stopped"
    with pytest.raises(TailscaleError, match="log in"):
        open_way(ADDRESS)
    program.state = "Running"
    program.allows_https = False
    with pytest.raises(ConsentNeededError) as asked:
        open_way(ADDRESS)
    assert asked.value.link == "https://login.tailscale.com/f/serve?node=n1"
    monkeypatch.setattr(tailscale, "_program", lambda: None)
    assert look(ADDRESS).state == "missing"
    with pytest.raises(TailscaleError, match="Install"):
        open_way(ADDRESS)


def test_what_others_show_there_is_left_alone(program: Program) -> None:
    program.target = "http://127.0.0.1:3000"
    with pytest.raises(TailscaleError, match="another program"):
        open_way(ADDRESS)
    close_way(ADDRESS)
    assert program.target == "http://127.0.0.1:3000"


def test_the_page_is_never_opened_to_the_internet(program: Program) -> None:
    program.is_public = True
    with pytest.raises(TailscaleError, match="Funnel"):
        open_way(ADDRESS)
    assert program.target is None


def test_a_program_that_waits_for_the_user_is_understood(monkeypatch: pytest.MonkeyPatch) -> None:
    def wait(command: list[str], **_: Any) -> None:
        raise subprocess.TimeoutExpired(command, 15, output=b"https://login.tailscale.com/f/x\n")

    monkeypatch.setattr(tailscale, "_program", lambda: Path("tailscale.exe"))
    monkeypatch.setattr(subprocess, "run", wait)
    assert tailscale._run("serve").stdout == "https://login.tailscale.com/f/x\n"
    assert look(ADDRESS).state == "stopped"  # an answer that is none


def test_a_new_name_of_the_laptop_is_noticed_at_the_start(program: Program, tmp_path: Path) -> None:
    phones = PhoneBook(tmp_path)
    server._keep_way_open(phones, ADDRESS, threading.Event())
    assert program.log == []  # no phone may come in, so nothing is opened
    phones.set_host("old.tail1234.ts.net")
    server._keep_way_open(phones, ADDRESS, threading.Event())
    assert PhoneBook(tmp_path).host == HOST
    assert program.target == ADDRESS


def test_the_start_waits_for_tailscale(
    program: Program, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    phones = PhoneBook(tmp_path)
    phones.set_host(HOST)
    program.state = "Starting"
    ended = threading.Event()

    def connect(_: float) -> bool:
        program.state = "Running"
        return False

    monkeypatch.setattr(ended, "wait", connect)
    server._keep_way_open(phones, ADDRESS, ended)
    assert program.target == ADDRESS


def test_closing_the_way_keeps_every_phone_out(program: Program, tmp_path: Path) -> None:
    site = "http://127.0.0.1"
    app = create_app("launch")
    client = TestClient(app, base_url=site, headers={"Origin": site})
    client.get("/", params={"token": "launch"})
    assert client.post("/api/phones/invite").status_code == 409
    program.allows_https = False
    answer = client.put("/api/phones/way", json={"open": True}).json()
    assert (answer["way"], answer["host"]) == ("off", "")
    assert answer["consent"].startswith("https://login.tailscale.com/")
    program.allows_https = True
    answer = client.put("/api/phones/way", json={"open": True}).json()
    assert (answer["way"], answer["host"]) == ("on", HOST)
    far = TestClient(app, base_url=f"https://{HOST}")
    assert far.get("/").status_code == 401 or "Connect this phone" in far.get("/").text
    client.put("/api/phones/way", json={"open": False})
    assert far.get("/").status_code == 400
    assert program.target is None


def test_a_phone_is_connected_on_the_page(
    program: Program,
    address: tuple[str, Runner],  # noqa: F811
    browser: Browser,
) -> None:
    url, _ = address
    page = browser.new_page()
    page.goto(f"{url}/?token=launch")
    program.state = "Stopped"
    page.goto(f"{url}/#phone")
    expect(page.get_by_text("it is not connected")).to_be_visible()
    program.state = "Running"
    page.get_by_role("button", name="Check again").click()
    page.get_by_role("button", name="Let my phone reach this laptop").click()
    page.get_by_role("button", name="Connect a phone").click()
    code = page.get_by_role("img", name="Code to scan with the phone")
    expect(code).to_be_visible()
    assert code.evaluate("image => image.naturalWidth") > 200
    page.get_by_role("button", name="Hide the code").click()
    expect(code).to_have_count(0)
    page.close()
