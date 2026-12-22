"""The web server behind the phone remote.

It serves one small page and a tiny JSON API, and is written to be safe on a
home network:

* it only answers private addresses, and only while the remote is turned on;
* everything except the empty page itself needs a paired phone's key, kept in
  an HttpOnly, SameSite=Strict cookie;
* requests with another site's Host or Origin are refused, so a web page open
  on the phone can't reach it;
* it can only do what ``Hub.command`` offers: volume, mute, profile, night
  mode and similar. It never runs commands or reads files by name.

The connection is plain HTTP, because phones reject certificates made at
home. Someone who can already listen in on the Wi-Fi could copy a phone's key.
"""

from __future__ import annotations

import ipaddress
import json
import socket
import threading
import time
from http import HTTPStatus
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable

from . import net
from .pairing import Pairing, Phone, phone_name

WEB = Path(__file__).parent / "web"
ICONS = Path(__file__).parent.parent / "ui" / "icons" / "hicolor" / "scalable" / "actions"
COOKIE = "surround_tuner"
COOKIE_DAYS = 390  # browsers cap cookies at 400 days; renewed on every visit
MAX_BODY = 4096
MAX_THREADS = 48
IDLE_TIMEOUT_S = 20
HEARTBEAT_S = 10

STATIC = {
    "/": (WEB / "index.html", "text/html; charset=utf-8"),
    "/app.js": (WEB / "app.js", "text/javascript; charset=utf-8"),
    "/app.css": (WEB / "app.css", "text/css; charset=utf-8"),
    "/icon.svg": (WEB / "icon.svg", "image/svg+xml"),
    "/icon-192.png": (WEB / "icon-192.png", "image/png"),
    "/icon-512.png": (WEB / "icon-512.png", "image/png"),
    "/manifest.webmanifest": (WEB / "manifest.webmanifest", "application/manifest+json"),
}


def _profile_icons() -> dict[str, tuple[Path, str]]:
    from ..profiles import ICON_KEYS

    return {f"/icons/{key}.svg": (ICONS / f"st-profile-{key}-symbolic.svg", "image/svg+xml") for key in ICON_KEYS}


class Hub:
    """Hands the current state to phones and their commands to the app."""

    def __init__(self, run: Callable[[str, dict[str, Any]], None]) -> None:
        """``run`` gets each command, on a server thread."""
        self._run = run
        self._cond = threading.Condition()
        self._state: dict[str, Any] = {}
        self._version = 0
        self._closed = False

    def publish(self, state: dict[str, Any]) -> None:
        with self._cond:
            if state != self._state:
                self._state = state
                self._version += 1
                self._cond.notify_all()

    def wake(self) -> None:
        """Let every connection check again whether its phone is still paired."""
        with self._cond:
            self._cond.notify_all()

    def close(self) -> None:
        with self._cond:
            self._closed = True
            self._cond.notify_all()

    @property
    def closed(self) -> bool:
        return self._closed

    def get(self) -> tuple[int, dict[str, Any]]:
        with self._cond:
            return self._version, self._state

    def wait(self, seen: int, timeout: float) -> tuple[int, dict[str, Any]]:
        with self._cond:
            if self._version == seen and not self._closed:
                self._cond.wait(timeout)
            return self._version, self._state

    def command(self, data: Any) -> bool:
        """Check a command and pass it on. ``False`` if it makes no sense."""
        if not isinstance(data, dict):
            return False
        cmd = data.get("cmd")
        on = data.get("on")
        if cmd == "volume":
            value = data.get("value")
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= 1:
                return False
            args: dict[str, Any] = {"value": float(value)}
        elif cmd in ("mute", "auto") and isinstance(on, bool):
            args = {"on": on}
        elif cmd == "profile" and isinstance(data.get("id"), str):
            args = {"id": data["id"][:64]}
        elif cmd == "toggle" and isinstance(on, bool) and isinstance(data.get("key"), str):
            args = {"key": data["key"][:64], "on": on}
        else:
            return False
        self._run(cmd, args)
        return True


def host_allowed(header: str | None) -> bool:
    """Accept this PC's address or local name. A page on another site that
    points its own domain at this PC (DNS rebinding) sends that domain here."""
    if not header:
        return False
    name = header.strip().lower()
    if name.startswith("["):
        name = name[1:].split("]", 1)[0]
    else:
        name = name.rsplit(":", 1)[0] if ":" in name else name
    try:
        ipaddress.ip_address(name)
        return True
    except ValueError:
        return name == "localhost" or name.endswith((".local", ".lan", ".home.arpa")) or "." not in name


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    # Lets the window and the background process take over from each other.
    allow_reuse_address = True

    def __init__(self, address: tuple[str, int], pairing: Pairing, hub: Hub) -> None:
        self.pairing = pairing
        self.hub = hub
        self.static = {**STATIC, **_profile_icons()}
        self._slots = threading.BoundedSemaphore(MAX_THREADS)
        super().__init__(address, _Handler)

    def verify_request(self, request, client_address) -> bool:
        return net.is_home_address(client_address[0])

    def process_request(self, request, client_address) -> None:
        if not self._slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self._slots.release()
            raise

    def process_request_thread(self, request, client_address) -> None:
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._slots.release()

    def handle_error(self, request, client_address) -> None:
        """Phones drop connections all the time; that isn't worth a trace."""


class _Handler(BaseHTTPRequestHandler):
    server: _Server
    protocol_version = "HTTP/1.1"
    server_version = "SurroundTuner"
    sys_version = ""
    timeout = IDLE_TIMEOUT_S

    def log_message(self, *_args) -> None:
        pass

    # ---- replies ----------------------------------------------------------------------

    def _headers(self, status: int, kind: str, length: int | None, extra: dict[str, str] | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", kind)
        if length is not None:
            self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()

    def _json(self, status: int, data: Any, extra: dict[str, str] | None = None) -> None:
        body = json.dumps(data).encode()
        self._headers(status, "application/json", len(body), extra)
        self.wfile.write(body)

    def _fail(self, status: HTTPStatus, error: str) -> None:
        # The request body may be unread, so don't reuse the connection.
        self.close_connection = True
        self._json(status, {"error": error}, {"Connection": "close"})

    @staticmethod
    def _cookie(value: str, days: int) -> dict[str, str]:
        return {"Set-Cookie": f"{COOKIE}={value}; Max-Age={days * 86400}; Path=/; HttpOnly; SameSite=Strict"}

    # ---- checks -----------------------------------------------------------------------

    def _token(self) -> str:
        try:
            jar = SimpleCookie(self.headers.get("Cookie") or "")
        except CookieError:
            return ""
        return jar[COOKIE].value if COOKIE in jar else ""

    def _phone(self) -> Phone | None:
        return self.server.pairing.check(self._token())

    def _body(self) -> Any:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return None
        if not 0 < length <= MAX_BODY:
            return None
        try:
            return json.loads(self.rfile.read(length))
        except ValueError:
            return None

    # ---- requests ---------------------------------------------------------------------

    def do_GET(self) -> None:
        if not host_allowed(self.headers.get("Host")):
            return self._fail(HTTPStatus.FORBIDDEN, "host")
        path = self.path.split("?", 1)[0]
        if path in self.server.static:
            return self._static(*self.server.static[path])
        if path not in ("/api/state", "/api/events"):
            return self._fail(HTTPStatus.NOT_FOUND, "not-found")
        phone = self._phone()
        if phone is None:
            return self._fail(HTTPStatus.UNAUTHORIZED, "pair")
        if path == "/api/events":
            return self._events(phone)
        self._json(HTTPStatus.OK, self.server.hub.get()[1], self._cookie(self._token(), COOKIE_DAYS))

    def do_POST(self) -> None:
        host_header = self.headers.get("Host")
        if not host_allowed(host_header):
            return self._fail(HTTPStatus.FORBIDDEN, "host")
        origin = self.headers.get("Origin")
        if origin is not None and origin.lower() != f"http://{host_header}".lower():
            return self._fail(HTTPStatus.FORBIDDEN, "origin")
        # Forms on other sites can't send this type without asking first.
        if (self.headers.get("Content-Type") or "").split(";")[0].strip() != "application/json":
            return self._fail(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, "json")
        data = self._body()
        if self.path == "/api/pair":
            return self._pair(data)
        phone = self._phone()
        if phone is None:
            return self._fail(HTTPStatus.UNAUTHORIZED, "pair")
        if self.path == "/api/command":
            if not self.server.hub.command(data):
                return self._fail(HTTPStatus.BAD_REQUEST, "command")
            return self._json(HTTPStatus.OK, {})
        if self.path == "/api/unpair":
            self.server.pairing.remove(phone.id)
            return self._json(HTTPStatus.OK, {}, self._cookie("", 0))
        return self._fail(HTTPStatus.NOT_FOUND, "not-found")

    def _static(self, path: Path, kind: str) -> None:
        try:
            body = path.read_bytes()
        except OSError:
            return self._fail(HTTPStatus.NOT_FOUND, "not-found")
        self._headers(HTTPStatus.OK, kind, len(body))
        self.wfile.write(body)

    def _pair(self, data: Any) -> None:
        proof = data.get("proof") if isinstance(data, dict) else None
        if not isinstance(proof, str) or not proof or len(proof) > 128:
            return self._fail(HTTPStatus.BAD_REQUEST, "proof")
        pairing = self.server.pairing
        if pairing.window is None:
            return self._fail(HTTPStatus.FORBIDDEN, "closed")
        result = pairing.pair(proof, phone_name(self.headers.get("User-Agent") or ""))
        if result is None:
            time.sleep(0.5)
            return self._fail(HTTPStatus.FORBIDDEN, "wrong" if pairing.window else "closed")
        phone, token = result
        self._json(HTTPStatus.OK, {"name": phone.name}, self._cookie(token, COOKIE_DAYS))

    def _events(self, phone: Phone) -> None:
        """Server-sent events: the state now, and again whenever it changes."""
        hub = self.server.hub
        self.close_connection = True
        self._headers(HTTPStatus.OK, "text/event-stream", None, {"Connection": "close"})
        self.connection.settimeout(IDLE_TIMEOUT_S)
        seen = -1
        while not hub.closed:
            version, state = hub.wait(seen, HEARTBEAT_S)
            if not self.server.pairing.is_paired(phone.id):
                self.wfile.write(b"event: unpaired\ndata: {}\n\n")
                return
            if hub.closed:
                return
            if version != seen:
                seen = version
                self.wfile.write(b"data: " + json.dumps(state).encode() + b"\n\n")
            else:
                self.wfile.write(b"event: ping\ndata: {}\n\n")
            self.wfile.flush()


class RemoteServer:
    """Starts and stops the server. ``start`` raises ``OSError`` if the port
    is taken."""

    def __init__(self, pairing: Pairing, hub: Hub, port: int, address: str = "0.0.0.0") -> None:
        self._hub = hub
        self._server = _Server((address, port), pairing, hub)
        self.port = self._server.server_address[1]
        self._thread = threading.Thread(target=self._server.serve_forever, kwargs={"poll_interval": 0.2},
                                        name="remote-server", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._hub.close()
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=2)


def pc_name() -> str:
    name = socket.gethostname().split(".", 1)[0]
    return name if name and name != "localhost" else "PC"
