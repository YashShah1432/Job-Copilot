"""The dashboard's local server: who may use it, and the page itself."""

import contextlib
import logging
import secrets
import socket
import sqlite3
import subprocess
import sys
import threading
import time
import webbrowser
from collections.abc import Awaitable, Callable
from contextlib import closing
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

import httpx2
import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ValidationError

from job_copilot import __version__
from job_copilot.console import say
from job_copilot.core.background import Waker, load_background, save_background
from job_copilot.core.health import HealthReport, code_state, run_health_checks
from job_copilot.core.notification import notify
from job_copilot.core.paths import get_user_data_dir
from job_copilot.core.phone_lock import LockError, PhoneLocks
from job_copilot.core.phone_messages import LABELS, TEST, Kind, Messenger, send_to
from job_copilot.core.phones import Phone, PhoneBook
from job_copilot.core.settings import Config, load_settings
from job_copilot.core.tailscale import TailscaleError, look, open_way
from job_copilot.core.web_push import PushGoneError, PushKey, Subscription
from job_copilot.packaged import is_packaged, show_message
from job_copilot.ui.api import SHOWN_ERRORS, judge_again, laptop_router, router
from job_copilot.ui.runs import Runner
from job_copilot.ui.window import Window, find_library

_LOG = logging.getLogger(__name__)
HOST = "127.0.0.1"
PORT = 8765
COOKIE = "jobcopilot"
STATIC = Path(__file__).parent / "static"
# It can only be sent over HTTPS, and only to this very address.
PHONE_COOKIE = "__Host-jobcopilot-phone"
_KEPT_SECONDS = 400 * 24 * 3600  # Chrome keeps no cookie for longer. Each visit counts anew.
_LAPTOP_HOSTS = (HOST, "localhost")
_OPEN = ("/", "/api/health", "/api/show")  # paths that work without the cookie
# The same for a phone. Chrome asks for some of them without telling who it is.
_OPEN_TO_PHONES = ("/", "/pair", "/api/pair", "/sw.js")
_UNLOCK = "/api/unlock"  # all that a connected phone can do while it is locked
# A run tells about itself, and the others only look something up.
_CHANGE_NOTHING = (
    _UNLOCK,
    "/api/run",
    "/api/suggestions",
    "/api/companies",
    "/api/phones/invite",
    "/api/notifications",
)
_STOP_SECONDS = 10
_WAY_TRIES, _WAY_SECONDS = 20, 30  # Tailscale may start later than JobCopilot
_HEADERS = {
    # Job texts come from strangers, so nothing but our own files may run or load.
    "Content-Security-Policy": "default-src 'self'; img-src 'self' data:; object-src 'none';"
    " base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
}
_CLOSED = (
    "<!doctype html><meta charset=utf-8><title>JobCopilot</title>"
    "<h1>Open JobCopilot again</h1><p>This page only works from the window that JobCopilot opens."
    " Start it again to get a new one.</p>"
)


def create_app(launch_token: str | None = None) -> FastAPI:
    """`launch_token` opens the dashboard once. After that, a cookie stands in for it."""
    app = FastAPI(
        title="JobCopilot", version=__version__, docs_url=None, redoc_url=None, openapi_url=None
    )
    app.state.code = code_state()
    app.state.launch_token = launch_token
    app.state.address = f"http://{HOST}:{PORT}"
    app.state.show = lambda: False
    app.state.paint = lambda look: None
    app.state.end = lambda: None
    app.state.waker = Waker(get_user_data_dir())
    app.state.is_closing = False
    app.state.changes, app.state.daily_report = 0, None
    phones = app.state.phones = PhoneBook(get_user_data_dir())
    messenger = Messenger(get_user_data_dir(), phones)
    app.state.runner = Runner(messenger.send)
    locks = PhoneLocks()
    session = secrets.token_urlsafe(32)

    @app.middleware("http")
    async def protect(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        host = request.headers.get("host", "").rpartition(":")[0] or request.headers.get("host")
        from_phone = host not in _LAPTOP_HOSTS
        if from_phone and not (phones.host and request.headers.get("host") == phones.host):
            # So that a website cannot reach this server by DNS rebinding.
            return Response("Invalid host header", 400)
        path, phone = request.url.path, None
        if from_phone:
            phone = phones.find(request.cookies.get(PHONE_COOKIE, ""))
            known = phone is not None
            is_open = path in _OPEN_TO_PHONES or path.startswith("/static/")
        else:
            cookie = request.cookies.get(COOKIE, "")
            known = secrets.compare_digest(cookie.encode(), session.encode())
            is_open = path in _OPEN
        request.state.from_phone = from_phone
        request.state.phone = phone
        if not known and not is_open:
            detail = "Connect this phone again." if from_phone else "Open JobCopilot again."
            response: Response = JSONResponse({"detail": detail}, 401)
        elif request.method not in ("GET", "HEAD") and not _is_own_page(request):
            response = JSONResponse({"detail": "This request came from another page."}, 403)
        elif (
            phone and phone.has_lock and not (is_open or path == _UNLOCK or locks.is_open(phone.id))
        ):
            response = JSONResponse({"detail": "Unlock JobCopilot first."}, 423)
        else:
            request.state.known = known
            response = await call_next(request)
            is_read = request.method in ("GET", "HEAD") or path.startswith(_CHANGE_NOTHING)
            if not is_read and response.status_code < 400:
                app.state.changes += 1
                response.headers["X-Changes"] = str(app.state.changes)
        response.headers.update(_HEADERS)
        if request.url.path.endswith(".pdf"):
            # Shown in a frame of our own page. The PDF viewer needs what the policy forbids.
            response.headers["Content-Security-Policy"] = "frame-ancestors 'self'"
        return response

    @app.get("/")
    def page(request: Request, token: str = "") -> Response:
        if request.state.from_phone:
            return _page_for_phone(request)
        expected = app.state.launch_token
        if token and expected and secrets.compare_digest(token.encode(), expected.encode()):
            app.state.launch_token = None
            # The redirect removes the token from the address bar.
            response: Response = RedirectResponse("/", 303)
            response.set_cookie(COOKIE, session, httponly=True, samesite="strict")
            return response
        if not request.state.known:
            return HTMLResponse(_CLOSED, 401)
        return _dashboard("laptop")

    @app.get("/pair")
    def pairing_page(request: Request) -> Response:
        """Opened by the code on the laptop. What follows the "#" stays in the phone."""
        if not request.state.from_phone:
            return RedirectResponse("/", 303)
        return HTMLResponse((STATIC / "pair.html").read_text(encoding="utf-8"))

    @app.get("/sw.js")
    def phone_helper() -> Response:
        """Shows a page on the phone while the laptop is away. It has to lie at the top."""
        return FileResponse(STATIC / "sw.js", media_type="text/javascript")

    @app.post("/api/pair")
    def pair(wanted: Pairing, request: Request, response: Response) -> dict[str, str]:
        if not request.state.from_phone:
            raise HTTPException(403, "Only a phone can be connected.")
        phone, secret = phones.pair(wanted.code, wanted.name)
        _remember_phone(response, secret)
        message = ("A phone was connected", f"{phone.name} can now open JobCopilot.")
        threading.Thread(target=notify, args=message, name="notify", daemon=True).start()
        return {"name": phone.name}

    def this_phone(request: Request) -> Phone:
        phone: Phone | None = request.state.phone
        if phone is None:
            raise HTTPException(403, "This can only be done on the phone.")
        return phone

    @app.get(_UNLOCK)
    def ask_to_unlock(request: Request) -> dict[str, Any]:
        """What the phone has to sign, with which key. Without a lock, `key_id` is empty."""
        phone = this_phone(request)
        return {"challenge": locks.challenge(phone.id), "key_id": phone.key_id, "host": phones.host}

    @app.post(_UNLOCK)
    def unlock(proof: Proof, request: Request) -> dict[str, bool]:
        phone = this_phone(request)
        if not phone.has_lock:
            raise LockError("This phone has no lock.")
        locks.unlock(
            phone.id,
            phones.host,
            phone.public_key,
            proof.client_data,
            proof.device_data,
            proof.signature,
        )
        return {"open": True}

    @app.put("/api/phone-lock")
    def add_lock(new: NewLock, request: Request) -> dict[str, bool]:
        phone = this_phone(request)
        if phone.has_lock:
            raise LockError("This phone has a lock already. Remove it first.")
        locks.check_new_key(phone.id, phones.host, new.public_key, new.client_data, new.device_data)
        phones.set_lock(phone.id, new.key_id, new.public_key)
        return {"has_lock": True}

    @app.delete("/api/phone-lock")
    def remove_lock(proof: Proof, request: Request) -> dict[str, bool]:
        """Only for the owner, and not for somebody who picks up the phone while it is open."""
        unlock(proof, request)
        phones.set_lock(this_phone(request).id, "", "")
        return {"has_lock": False}

    @app.get("/api/notifications")
    def read_notifications(request: Request) -> dict[str, Any]:
        """What this phone is told, and the key with which its browser lets JobCopilot in."""
        phone = this_phone(request)
        kinds = [
            {"name": kind, "label": label, "wanted": kind not in phone.quiet_about}
            for kind, label in LABELS.items()
        ]
        key = PushKey.of(get_user_data_dir()).public
        return {"on": phone.push is not None, "key": key, "kinds": kinds}

    @app.put("/api/notifications")
    def write_notifications(wanted: WantedNotifications, request: Request) -> dict[str, Any]:
        phones.set_push(this_phone(request).id, wanted.push, wanted.quiet_about)
        request.state.phone = phones.get(this_phone(request).id)
        return read_notifications(request)

    @app.delete("/api/notifications")
    def stop_notifications(request: Request) -> dict[str, bool]:
        phones.set_push(this_phone(request).id, None)
        return {"on": False}

    @app.post("/api/notifications/test")
    def test_notifications(request: Request) -> dict[str, bool]:
        phone = this_phone(request)
        try:
            send_to(get_user_data_dir(), phone, TEST)
        except PushGoneError:
            phones.set_push(phone.id, None)
            raise
        return {"sent": True}

    @app.get("/api/health")
    def health() -> HealthReport:
        return run_health_checks()

    @app.post("/api/show")
    def show_window() -> dict[str, bool]:
        """For a second start. Tells whether there is a window, which then comes to the front."""
        is_closing = app.state.is_closing  # without a window, but it still ends its work
        return {"shown": not is_closing and app.state.show(), "closing": is_closing}

    app.include_router(router)
    app.include_router(laptop_router)
    app.mount("/static", StaticFiles(directory=STATIC))

    async def show(_: Request, error: Exception) -> Response:
        if isinstance(error, ValidationError | RequestValidationError):
            first = error.errors()[0]
            place = " > ".join(str(part) for part in first["loc"] if part != "body")
            return JSONResponse({"detail": f"{place or 'Settings'}: {first['msg']}"}, 422)
        return JSONResponse({"detail": str(error)}, 422)

    async def missing(_: Request, __: Exception) -> Response:
        return JSONResponse({"detail": "Not found."}, 404)

    for kind in (*SHOWN_ERRORS, RequestValidationError):
        app.add_exception_handler(kind, show)
    app.add_exception_handler(KeyError, missing)
    return app


class Pairing(BaseModel):
    code: str = Field(max_length=100)
    name: str = Field(max_length=200)


class Proof(BaseModel):
    """That the phone recognised its owner just now."""

    client_data: str = Field(max_length=4000)
    device_data: str = Field(max_length=4000)
    signature: str = Field(max_length=1000)


class NewLock(BaseModel):
    key_id: str = Field(min_length=1, max_length=1000)
    public_key: str = Field(min_length=1, max_length=1000)
    client_data: str = Field(max_length=4000)
    device_data: str = Field(max_length=4000)


class WantedNotifications(BaseModel):
    push: Subscription
    # None: as the user chose before.
    quiet_about: list[Kind] | None = None


def _remember_phone(response: Response, secret: str) -> None:
    response.set_cookie(
        PHONE_COOKIE, secret, max_age=_KEPT_SECONDS, secure=True, httponly=True, samesite="strict"
    )


def _page_for_phone(request: Request) -> Response:
    if request.state.phone is None:
        return HTMLResponse((STATIC / "pair.html").read_text(encoding="utf-8"))
    response = _dashboard("phone")
    _remember_phone(response, request.cookies[PHONE_COOKIE])
    return response


def _dashboard(device: Literal["laptop", "phone"]) -> Response:
    text = (STATIC / "index.html").read_text(encoding="utf-8")
    text = text.replace('data-look="night"', f'data-look="{_look()}"', 1)
    return HTMLResponse(text.replace('data-device="laptop"', f'data-device="{device}"', 1))


def _look() -> Literal["night", "day"]:
    """By night or by day. Settings that cannot be read are reported on the page itself."""
    try:
        return load_settings(get_user_data_dir() / "config.json", Config).look
    except (OSError, ValueError):
        return "night"


def _is_own_page(request: Request) -> bool:
    origin = urlsplit(request.headers.get("origin", ""))
    scheme = "https" if request.state.from_phone else "http"
    return origin.scheme == scheme and origin.netloc == request.headers.get("host")


def _is_running() -> bool:
    """Whether another JobCopilot serves the dashboard already."""
    try:
        health = httpx2.get(f"http://{HOST}:{PORT}/api/health", timeout=5, trust_env=False)
        return bool({"status", "version", "checks"} <= health.json().keys())
    except (httpx2.HTTPError, ValueError, AttributeError):
        return False


def _is_taken() -> bool:
    # Trying to connect would take Windows two seconds if nothing is there.
    with closing(socket.socket()) as probe:
        try:
            probe.bind((HOST, PORT))
        except OSError:
            return True
    return False


def _show_running() -> Literal["shown", "closing", "no window"]:
    """Bring the window of the copy that is running to the front, if it has one."""
    address = f"http://{HOST}:{PORT}"
    try:
        answer = httpx2.post(
            f"{address}/api/show", headers={"Origin": address}, timeout=5, trust_env=False
        )
        about = answer.json() if answer.is_success else {}
        if about.get("closing") is True:
            return "closing"
        return "shown" if about.get("shown") is True else "no window"
    except (httpx2.HTTPError, ValueError, AttributeError):
        return "no window"


def _wait_until_ended() -> bool:
    """Whether the copy that is closing has ended, which takes as long as its browser does."""
    deadline = time.monotonic() + 2 * _STOP_SECONDS + 5
    while _is_taken():
        if time.monotonic() > deadline:
            return False
        time.sleep(0.2)
    return True


def _tell_where_it_went() -> None:
    """Once, or somebody would think that closing the window ended JobCopilot."""
    data_dir = get_user_data_dir()
    background = load_background(data_dir)
    if background.was_told:
        return
    background.was_told = True
    save_background(data_dir, background)
    text = "It stays near the clock. Click its icon to open it, or right-click it to end it."
    message = ("JobCopilot goes on without its window", text)
    threading.Thread(target=notify, args=message, name="notify", daemon=True).start()


def _keep_way_open(phones: PhoneBook, address: str, end: threading.Event) -> None:
    """If a phone may come in: the laptop can have a new name, or the way was closed elsewhere."""
    for _ in range(_WAY_TRIES):
        if not phones.host:
            return
        try:
            way = look(address)
            if way.state == "off":
                phones.set_host(open_way(address))
                return
            if way.state == "on":
                phones.set_host(way.host)
                return
        except TailscaleError as error:
            _LOG.warning("The way for the phone is not open: %s", error)
        if end.wait(_WAY_SECONDS):
            return


def serve(*, in_background: bool = False) -> int:
    """Run the dashboard until the user ends it, at first without its window if `in_background`."""
    if _is_taken():
        if not _is_running():
            return _give_up(
                f"Another program uses port {PORT}, which JobCopilot needs. Close it and try again."
            )
        if in_background:  # Windows started it, and nobody asked for a window
            return 0
        state = _show_running()
        if state == "shown":
            say("JobCopilot is already open.")
            return 0
        if state == "no window" or not _wait_until_ended():
            say("JobCopilot is already open, so its page was opened again.")
            say("If it was updated since then, press Restart on that page.")
            webbrowser.open(f"http://{HOST}:{PORT}/")
            return 0
    library = find_library()
    if library is None and is_packaged():  # nobody could end it without a window
        return _give_up(
            "JobCopilot needs Microsoft's WebView2 Runtime to show its window. Install it from"
            " Microsoft's website, then start JobCopilot again."
        )
    token = secrets.token_urlsafe(32)
    # The access log would contain the token.
    app = create_app(token)
    server = uvicorn.Server(
        uvicorn.Config(
            app, host=HOST, port=PORT, log_config=None, log_level="warning", access_log=False
        )
    )
    try:
        judge_again()  # an update can bring new rules
    except (OSError, ValueError, sqlite3.Error) as error:
        say(f"The known jobs could not be checked again. {error}")
    must_restart, has_ended = threading.Event(), threading.Event()
    threading.Thread(
        target=_keep_way_open,
        args=(app.state.phones, app.state.address, has_ended),
        name="way",
        daemon=True,
    ).start()

    address = f"http://{HOST}:{PORT}/?token={token}"
    if library:
        window = Window(
            library,
            address,
            _look(),
            stays=lambda: load_background(get_user_data_dir()).stays,
            on_hidden=_tell_where_it_went,
            hidden=in_background,
        )

        def show() -> bool:
            window.show()
            return True

        def restart_window() -> None:
            must_restart.set()
            window.close()

        app.state.show, app.state.restart = show, restart_window
        app.state.paint, app.state.end = window.paint, window.close
        return _serve_in_window(app, server, window, must_restart)

    say("The dashboard opens in your browser. Keep this window open, and press Ctrl+C to end it.")

    def restart() -> None:
        must_restart.set()
        server.should_exit = True

    def end() -> None:
        server.should_exit = True

    app.state.restart, app.state.end = restart, end

    def open_when_ready() -> None:
        while not server.started:
            if server.should_exit or finished.wait(0.1):
                return
        webbrowser.open(address)

    finished = threading.Event()
    threading.Thread(target=open_when_ready, daemon=True).start()
    try:
        server.run()
    except KeyboardInterrupt:  # Ctrl+C, once everything is closed
        return 0
    except SystemExit:
        return 1
    finally:
        finished.set()
    return _run_updated_program() if must_restart.is_set() else 0


def _give_up(reason: str) -> int:
    say(reason)
    if is_packaged():
        show_message(reason)
    return 1


def _serve_in_window(
    app: FastAPI, server: uvicorn.Server, window: Window, must_restart: threading.Event
) -> int:
    say("JobCopilot opens in its own window.")
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        thread.join(0.05)
        if not thread.is_alive():
            return 1
    waker: Waker = app.state.waker
    waker.start()
    try:
        window.run()
    finally:
        waker.stop()
        app.state.is_closing = True
        # Lets a run close its browser and save the login first.
        runner: Runner = app.state.runner
        runner.stop()
        runner.wait(_STOP_SECONDS)
        server.should_exit = True
        thread.join(_STOP_SECONDS)
    return _run_updated_program() if must_restart.is_set() else 0


def _run_updated_program() -> int:
    """Run the dashboard with the new code in this same window, until the user ends it."""
    module = [] if is_packaged() else ["-P", "-m", "job_copilot.main"]
    command = [sys.executable, *module]
    process = subprocess.Popen(command)  # noqa: S603 - fixed arguments
    while True:
        # Ctrl+C reaches both programs, and the new one then ends by itself.
        with contextlib.suppress(KeyboardInterrupt):
            return process.wait()
