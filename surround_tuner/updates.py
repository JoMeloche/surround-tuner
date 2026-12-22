"""Find, download and install new versions of the app.

Every GitHub release carries a ready-made Flatpak bundle. The app reads the
release list, downloads the bundle for this PC, checks it against the SHA-256
GitHub publishes for it, and asks the host's ``flatpak`` to install it over the
running version. The sound engine is a separate service, so audio keeps
playing; the new version is used the next time the app starts.
"""

from __future__ import annotations

import configparser
import errno
import hashlib
import http.client
import json
import os
import platform
import shutil
import tempfile
import threading
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from . import __version__, paths
from .changelog import REPO_URL, Notes, is_newer, parse_version
from .engine import host

API_URL = "https://api.github.com/repos/jomeloche/surround-tuner/releases?per_page=30"
DOWNLOAD_PREFIX = f"{REPO_URL}/releases/download/"
RELEASES_PAGE = f"{REPO_URL}/releases"
USER_AGENT = f"SurroundTuner/{__version__}"
TIMEOUT = 20
# Installing can also fetch a new GNOME runtime (about 1 GB unpacked).
INSTALL_TIMEOUT = 60 * 60
AGENT_UNIT = "surround-tuner-agent.service"


class UpdateError(Exception):
    """Something went wrong; the message is meant for the user."""


class Cancelled(Exception):
    pass


@dataclass(frozen=True)
class Bundle:
    url: str
    size: int
    sha256: str


@dataclass(frozen=True)
class Update:
    version: str
    notes: tuple[Notes, ...]  # every version newer than this one, newest first
    bundle: Bundle | None  # None when there is no build for this PC
    page: str


# ---- finding updates ---------------------------------------------------------


def arch() -> str:
    machine = platform.machine().lower()
    return {"amd64": "x86_64", "arm64": "aarch64"}.get(machine, machine)


def _bundle(release: dict, machine: str) -> Bundle | None:
    # GitHub writes the owner's name with its own capitals in these links.
    for asset in release.get("assets") or []:
        name, url = asset.get("name", ""), asset.get("browser_download_url", "")
        kind, _, digest = (asset.get("digest") or "").partition(":")
        if (name.endswith(f"-{machine}.flatpak") and url.lower().startswith(DOWNLOAD_PREFIX.lower())
                and asset.get("state", "uploaded") == "uploaded"
                and kind == "sha256" and digest):
            return Bundle(url, int(asset.get("size") or 0), digest.lower())
    return None


def find_update(releases: list[dict], current: str = __version__, machine: str | None = None) -> Update | None:
    """The newest release above ``current``, with the notes of all the versions in between."""
    newer = [r for r in releases
             if not r.get("draft") and not r.get("prerelease") and is_newer(r.get("tag_name", ""), current)]
    if not newer:
        return None
    newer.sort(key=lambda r: parse_version(r["tag_name"]), reverse=True)
    newest = newer[0]
    return Update(
        version=newest["tag_name"].lstrip("v"),
        notes=tuple(Notes(r["tag_name"].lstrip("v"), (r.get("published_at") or "")[:10], r.get("body") or "")
                    for r in newer),
        bundle=_bundle(newest, machine or arch()),
        page=f"{RELEASES_PAGE}/tag/{newest['tag_name']}",
    )


def _open(url: str, accept: str):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": accept})
    try:
        return urllib.request.urlopen(req, timeout=TIMEOUT)
    except urllib.error.HTTPError as exc:
        if exc.code in (403, 429):
            raise UpdateError("GitHub is limiting requests from your network. Try again in an hour.") from exc
        raise UpdateError(f"GitHub answered with an error ({exc.code}). Try again later.") from exc
    except OSError as exc:
        raise UpdateError("Could not reach GitHub. Check your internet connection.") from exc


def check() -> Update | None:
    try:
        with _open(API_URL, "application/vnd.github+json") as resp:
            releases = json.load(resp)
    except (OSError, ValueError) as exc:
        raise UpdateError("Could not read the list of versions from GitHub. Try again later.") from exc
    return find_update(releases if isinstance(releases, list) else [])


# ---- how this copy is installed ------------------------------------------------


@dataclass(frozen=True)
class Installation:
    scope: str  # "user", "system", or "" when not a Flatpak
    instance: str = ""

    @property
    def can_update(self) -> bool:
        return bool(self.scope)


def parse_installation(flatpak_info: str) -> Installation:
    info = configparser.ConfigParser(interpolation=None, strict=False)
    try:
        info.read_string(flatpak_info)
    except configparser.Error:
        return Installation("")
    app_path = info.get("Instance", "app-path", fallback="")
    if not app_path:
        return Installation("")
    scope = "system" if app_path.startswith("/var/lib/flatpak/") else "user"
    return Installation(scope, info.get("Instance", "instance-id", fallback=""))


def installation() -> Installation:
    try:
        return parse_installation(Path("/.flatpak-info").read_text())
    except OSError:
        return Installation("")


# ---- downloading ---------------------------------------------------------------


def download_dir() -> Path:
    """A folder the host sees at the same path as the app does."""
    base = os.environ.get("XDG_CACHE_HOME")
    return (Path(base) if base else Path.home() / ".cache") / "surround-tuner-update"


def clear_downloads() -> None:
    shutil.rmtree(download_dir(), ignore_errors=True)


def download(bundle: Bundle, progress: Callable[[int, int], None], cancel: threading.Event) -> Path:
    """Download into a folder of its own, which is removed again on any failure."""
    folder: Path | None = None
    digest = hashlib.sha256()
    done = 0
    try:
        download_dir().mkdir(parents=True, exist_ok=True)
        folder = Path(tempfile.mkdtemp(dir=download_dir()))
        target = folder / "surround-tuner.flatpak"
        with _open(bundle.url, "application/octet-stream") as resp, target.open("wb") as out:
            # read1 returns whatever has arrived, so progress and cancelling
            # stay quick on a slow connection.
            while chunk := resp.read1(128 * 1024):
                if cancel.is_set():
                    raise Cancelled
                out.write(chunk)
                digest.update(chunk)
                done += len(chunk)
                progress(done, bundle.size)
        if cancel.is_set():
            raise Cancelled
        if done < bundle.size:
            raise UpdateError("The download was cut off. Check your internet connection and try again.")
        if digest.hexdigest() != bundle.sha256:
            raise UpdateError("The download arrived damaged, so it was not installed. Try again.")
        return target
    except BaseException as exc:
        if folder is not None:
            shutil.rmtree(folder, ignore_errors=True)
        if isinstance(exc, (OSError, http.client.HTTPException)):
            if getattr(exc, "errno", None) == errno.ENOSPC:
                raise UpdateError("There is not enough free disk space for the update.") from exc
            raise UpdateError("The download was interrupted. Check your internet connection and try again.") from exc
        raise


# ---- installing ----------------------------------------------------------------


def install(bundle_path: Path, where: Installation) -> None:
    result = host.run(
        # LC_ALL=C keeps flatpak's messages in English, so they can be recognised.
        ["env", "LC_ALL=C", "flatpak", "install", f"--{where.scope}", "--noninteractive", "--bundle",
         str(bundle_path)],
        timeout=INSTALL_TIMEOUT,
    )
    shutil.rmtree(bundle_path.parent, ignore_errors=True)
    if result.ok or "already installed" in result.stderr:
        # The background helper (auto-switch, phone remote) runs the app's code
        # too. It may not exist, so the result doesn't matter.
        host.run(["systemctl", "--user", "try-restart", AGENT_UNIT], timeout=30)
        return
    if result.returncode == 124:
        raise UpdateError("Installing took too long and was stopped. Try again.")
    lines = [line.strip() for line in result.stderr.splitlines() if line.strip()]
    errors = [line for line in lines if line.lower().startswith("error")]
    detail = (errors or lines or ["Flatpak gave no reason."])[-1]
    raise UpdateError(f"Flatpak could not install the update. {detail}")


def reopen_argv(where: Installation) -> list[str]:
    """Host command that waits for this copy to close, then opens the new one.

    It returns at once and leaves the waiting to a background shell, so it is
    safely running on the host before the app quits. The wait is capped in
    case the old copy is slow to close.
    """
    script = (
        'i=0; while [ "$i" -lt 50 ] && flatpak ps --columns=instance | grep -qx -- "$1"; '
        'do i=$((i + 1)); sleep 0.2; done; exec flatpak run "$2"'
    )
    return ["sh", "-c", 'setsid sh -c "$1" sh "$2" "$3" </dev/null >/dev/null 2>&1 &', "sh",
            script, where.instance or "none", paths.APP_ID]


def reopen(where: Installation) -> bool:
    return host.run(reopen_argv(where)).ok


# ---- remembered choices --------------------------------------------------------


class Settings:
    """Whether to look for updates, and which version ran last."""

    def __init__(self) -> None:
        self.auto_check = True
        self.last_version = ""
        try:
            data = json.loads(self._path().read_text())
            self.auto_check = bool(data.get("auto_check", True))
            self.last_version = str(data.get("last_version", ""))
        except (OSError, ValueError, AttributeError):
            pass

    @staticmethod
    def _path() -> Path:
        return paths.app_dir() / "updates.json"

    def save(self) -> None:
        path = self._path()
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name(path.name + ".tmp")
            tmp.write_text(json.dumps({"auto_check": self.auto_check, "last_version": self.last_version}, indent=2))
            tmp.replace(path)
        except OSError:
            pass  # only costs the user a repeated message

    def note_running_version(self, version: str = __version__) -> str:
        """Remember this version. Returns the older version this one replaced, if any."""
        previous = self.last_version
        if previous != version:
            self.last_version = version
            self.save()
        return previous if previous and is_newer(version, previous) else ""
