"""Which phones may use the remote, and how a new one gets in.

Pairing only works during the few minutes after "Pair a phone" is pressed on
the PC, for one phone. The QR code carries a long random secret; typing the
address by hand uses a 6-digit code instead, which stops working after a few
wrong tries. A paired phone gets its own random key. Only a hash of that key
is stored here, and removing the phone makes the key useless at once.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable

DEFAULT_PORT = 47815
PAIR_SECONDS = 180
MAX_WRONG_CODES = 5
MAX_PHONES = 12
SEEN_SAVE_S = 600


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


@dataclass
class Phone:
    id: str
    name: str
    token_hash: str
    paired_at: float = 0.0
    last_seen: float = 0.0


@dataclass
class RemoteSettings:
    enabled: bool = False
    port: int = DEFAULT_PORT
    phones: list[Phone] = field(default_factory=list)

    @classmethod
    def load(cls, path: Path) -> "RemoteSettings":
        out = cls()
        try:
            data = json.loads(path.read_text())
            port = int(data.get("port", DEFAULT_PORT))
            out.port = port if 1024 <= port <= 65535 else DEFAULT_PORT
            for item in data.get("phones") or []:
                if item.get("id") and item.get("token_hash"):
                    out.phones.append(Phone(str(item["id"]), str(item.get("name") or "Phone"),
                                            str(item["token_hash"]), float(item.get("paired_at") or 0),
                                            float(item.get("last_seen") or 0)))
            out.enabled = data.get("enabled") is True
        except (OSError, ValueError, TypeError, AttributeError):
            # Anything unreadable means off.
            out.enabled = False
        return out

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(asdict(self), f, indent=2)
        os.replace(tmp, path)


@dataclass(frozen=True)
class PairingWindow:
    code: str
    secret: str
    ends_at: float


class Pairing:
    """Thread-safe: the web server's threads and the app both use it."""

    def __init__(self, path: Path, clock: Callable[[], float] = time.time) -> None:
        self._path = path
        self._clock = clock
        self._lock = threading.RLock()
        self.settings = RemoteSettings.load(path)
        self._window: PairingWindow | None = None
        self._wrong = 0
        # Called, on any thread, when phones or the pairing window change.
        self.on_change: Callable[[], None] = lambda: None

    def save(self) -> None:
        with self._lock:
            self.settings.save(self._path)

    # ---- the pairing window ------------------------------------------------------

    def open_window(self) -> PairingWindow:
        with self._lock:
            self._wrong = 0
            self._window = PairingWindow(f"{secrets.randbelow(10**6):06d}", secrets.token_urlsafe(18),
                                         self._clock() + PAIR_SECONDS)
            return self._window

    def close_window(self) -> None:
        with self._lock:
            self._window = None

    @property
    def window(self) -> PairingWindow | None:
        with self._lock:
            if self._window is not None and self._clock() >= self._window.ends_at:
                self._window = None
            return self._window

    def pair(self, proof: str, name: str) -> tuple[Phone, str] | None:
        """Exchange the code or the QR secret for a key. ``None`` if it is
        wrong or pairing isn't open."""
        with self._lock:
            window = self.window
            if window is None or len(self.settings.phones) >= MAX_PHONES:
                return None
            given = proof.strip().encode()
            digits = "".join(proof.split()).encode()
            # Compare both, so timing doesn't tell which one was close.
            ok_secret = hmac.compare_digest(given, window.secret.encode())
            ok_code = hmac.compare_digest(digits, window.code.encode())
            if not (ok_secret or ok_code):
                self._wrong += 1
                if self._wrong >= MAX_WRONG_CODES:
                    self._window = None
                    self.on_change()
                return None
            self._window = None
            token = secrets.token_urlsafe(32)
            now = self._clock()
            phone = Phone(secrets.token_hex(6), self._unique_name(name), _hash(token), now, now)
            self.settings.phones.append(phone)
            self.save()
        self.on_change()
        return phone, token

    def _unique_name(self, name: str) -> str:
        name = " ".join("".join(c for c in name if c.isprintable()).split())[:40] or "Phone"
        taken = {p.name for p in self.settings.phones}
        out, n = name, 2
        while out in taken:
            out, n = f"{name} {n}", n + 1
        return out

    # ---- paired phones --------------------------------------------------------------

    def check(self, token: str) -> Phone | None:
        if not token:
            return None
        digest = _hash(token)
        with self._lock:
            found = None
            for phone in self.settings.phones:
                if hmac.compare_digest(phone.token_hash, digest):
                    found = phone
            if found is not None:
                now = self._clock()
                if now - found.last_seen > SEEN_SAVE_S:
                    found.last_seen = now
                    self.save()
            return found

    def is_paired(self, phone_id: str) -> bool:
        with self._lock:
            return any(p.id == phone_id for p in self.settings.phones)

    def remove(self, phone_id: str) -> None:
        with self._lock:
            self.settings.phones = [p for p in self.settings.phones if p.id != phone_id]
            self.save()
        self.on_change()

    def phones(self) -> list[Phone]:
        with self._lock:
            return list(self.settings.phones)


def phone_name(user_agent: str) -> str:
    """A readable name from a browser's user agent. Android browsers mostly
    hide the model these days, so this is often just "Android phone"."""
    ua = user_agent or ""
    if "iPhone" in ua:
        return "iPhone"
    if "iPad" in ua:
        return "iPad"
    if "Android" in ua:
        part = ua.split("Android", 1)[1].split(")", 1)[0]
        bits: list[Any] = [b.strip() for b in part.split(";")[1:]]
        model = next((b.split(" Build")[0] for b in bits if b and b not in ("K", "wv", "Mobile")
                      and not b.startswith("rv:")), "")
        return model or "Android phone"
    for word, label in (("Windows", "Windows PC"), ("Macintosh", "Mac"), ("Linux", "Linux PC")):
        if word in ua:
            return label
    return "Phone"
