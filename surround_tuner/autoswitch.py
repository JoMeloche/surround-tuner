"""Decide which profile to use from what is playing.

``AutoSwitcher`` is a plain state machine without timers or audio: tell it
which triggers are active and what time it is, and it says which profile to
switch to. The rules:

* When a trigger starts, its profile is used. If several are active, the one
  that started last wins, and when it stops the one before it takes over.
* A trigger only counts after ``START_DELAY_S`` of sound, so a notification
  doesn't switch anything, and only stops after ``hold_s`` of quiet, so
  pausing a film doesn't either.
* When everything has stopped, go back to the profile that was in use before.
* A profile picked by hand always stays until something new starts. If it
  belongs to what is playing now (the other console on the same TV input), it
  still goes back afterwards.
"""

from __future__ import annotations

from typing import Any, Callable, Iterable

from .profiles import SavedProfile

START_DELAY_S = 1.5


class AutoSwitcher:
    def __init__(self, resolve: Callable[[str], SavedProfile | None], state: dict[str, Any] | None = None) -> None:
        """``resolve`` maps a trigger key to its profile, or ``None``."""
        self._resolve = resolve
        self.home: str | None = None
        self.engaged: list[str] = []  # oldest first
        self.manual = False
        self._pending: dict[str, float] = {}  # seen, but not long enough yet
        self._quiet: dict[str, float] = {}  # engaged, but quiet since
        self._load(state or {})

    # ---- persistence --------------------------------------------------------------

    def _load(self, state: dict[str, Any]) -> None:
        engaged = state.get("engaged")
        if isinstance(engaged, list):
            self.engaged = [str(k) for k in engaged]
        if self.engaged:
            home = state.get("home")
            self.home = str(home) if home else None
            self.manual = bool(state.get("manual"))

    def state(self) -> dict[str, Any]:
        if not self.engaged:
            return {}
        return {"engaged": list(self.engaged), "home": self.home, "manual": self.manual}

    def reset(self) -> None:
        self.home = None
        self.engaged = []
        self.manual = False
        self._pending.clear()
        self._quiet.clear()

    # ---- events -------------------------------------------------------------------

    def picked(self, profile_id: str) -> None:
        """The user picked a profile by hand."""
        if not self.engaged:
            return
        self.manual = True
        saved_keys = {k for k in self.engaged
                      if (p := self._resolve(k)) is not None and p.id == profile_id}
        if not saved_keys:
            self.home = profile_id

    def update(self, active: Iterable[str], current: str, now: float, hold_s: float,
               go_back: bool = True) -> str | None:
        """Returns the profile to switch to, or ``None`` to stay."""
        active = {k for k in active if self._resolve(k) is not None}

        started = []
        for key in sorted(active):
            self._quiet.pop(key, None)
            if key in self.engaged:
                continue
            since = self._pending.setdefault(key, now)
            if now - since >= START_DELAY_S:
                started.append((since, key))
                del self._pending[key]
        for key in [k for k in self._pending if k not in active]:
            del self._pending[key]

        ended = []
        for key in self.engaged:
            if key in active:
                continue
            if self._resolve(key) is None or now - self._quiet.setdefault(key, now) >= hold_s:
                ended.append(key)

        target = None
        if ended:
            was_current = self.engaged[-1] in ended
            for key in ended:
                self.engaged.remove(key)
                self._quiet.pop(key, None)
            if was_current and self.engaged and not self.manual:
                target = self._profile_id(self.engaged[-1])
        if started:
            if not self.engaged and self.home is None:
                self.home = current
            self.engaged += [key for _, key in sorted(started)]
            self.manual = False
            target = self._profile_id(self.engaged[-1])
        elif ended and not self.engaged:
            home, self.home, self.manual = self.home, None, False
            target = home if go_back else None
        return target if target != current else None

    def next_check(self, now: float, hold_s: float) -> float | None:
        """Seconds until ``update`` could act again without a new event."""
        waits = [START_DELAY_S - (now - t) for t in self._pending.values()]
        waits += [hold_s - (now - t) for t in self._quiet.values()]
        return max(0.0, min(waits)) if waits else None

    def _profile_id(self, key: str) -> str | None:
        saved = self._resolve(key)
        return saved.id if saved else None
