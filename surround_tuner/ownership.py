"""Make sure one process at a time is in charge.

Auto-switch and the phone remote run inside the app while its window is open,
and in a small background process (``--agent``) while it isn't. The two take
turns through two lock files:

* ``window.lock`` is held by the app for as long as it runs.
* ``owner.lock`` is held by whichever process is in charge.

The background process steps aside when it sees that ``window.lock`` is taken,
and comes back when it is free. The kernel drops the locks when a process
ends, so a crash can't leave both or neither in charge.
"""

from __future__ import annotations

import fcntl
import os
import time
from pathlib import Path


class FileLock:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._fd: int | None = None

    @property
    def held(self) -> bool:
        return self._fd is not None

    def acquire(self, timeout: float = 0.0) -> bool:
        if self._fd is not None:
            return True
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.path, os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)
        deadline = time.monotonic() + timeout
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                self._fd = fd
                return True
            except OSError:
                if time.monotonic() >= deadline:
                    os.close(fd)
                    return False
                time.sleep(0.02)

    def release(self) -> None:
        if self._fd is not None:
            os.close(self._fd)
            self._fd = None

    def is_free(self) -> bool:
        """Whether nobody holds the lock right now."""
        if self._fd is not None:
            return False
        if not self.acquire():
            return False
        self.release()
        return True


def window_lock(app_dir: Path) -> FileLock:
    return FileLock(app_dir / "window.lock")


def owner_lock(app_dir: Path) -> FileLock:
    return FileLock(app_dir / "owner.lock")
