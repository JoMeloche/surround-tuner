"""Run commands on the host, from a normal install or from inside the Flatpak."""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass

from ..paths import in_flatpak


@dataclass
class Result:
    returncode: int
    stdout: str
    stderr: str

    @property
    def ok(self) -> bool:
        return self.returncode == 0


def host_argv(argv: list[str]) -> list[str]:
    if in_flatpak():
        return ["flatpak-spawn", "--host", *argv]
    return list(argv)


def run(argv: list[str], timeout: float = 10.0, input: str | None = None) -> Result:
    try:
        proc = subprocess.run(
            host_argv(argv), capture_output=True, text=True, timeout=timeout, input=input,
        )
    except FileNotFoundError as exc:
        return Result(127, "", str(exc))
    except subprocess.TimeoutExpired:
        return Result(124, "", f"{argv[0]} timed out")
    return Result(proc.returncode, proc.stdout, proc.stderr)


def run_bytes(argv: list[str], timeout: float = 10.0) -> tuple[int, bytes]:
    """Run a command and return its exit code and raw stdout."""
    try:
        proc = subprocess.run(host_argv(argv), capture_output=True, timeout=timeout)
    except FileNotFoundError:
        return 127, b""
    except subprocess.TimeoutExpired as exc:
        return 124, exc.stdout or b""
    return proc.returncode, proc.stdout


def spawn(argv: list[str]) -> subprocess.Popen | None:
    """Start a command without waiting for it."""
    try:
        return subprocess.Popen(host_argv(argv), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except FileNotFoundError:
        return None


def open_stream(argv: list[str]) -> subprocess.Popen | None:
    """Start a command and read its stdout as it runs. The command also ends
    when the app goes away: its pipe closes, and on the host side of the
    Flatpak ``--watch-bus`` stops it."""
    full = host_argv(argv)
    if full[0] == "flatpak-spawn":
        full.insert(1, "--watch-bus")
    try:
        return subprocess.Popen(full, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL)
    except FileNotFoundError:
        return None


def has_command(name: str) -> bool:
    if in_flatpak():
        return run(["sh", "-c", f"command -v {name}"], timeout=5).ok
    return shutil.which(name) is not None
