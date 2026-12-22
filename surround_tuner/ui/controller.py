"""Glue between the UI and the engine.

Holds the profile, saves it, and applies changes to the engine on a worker
thread with a short debounce, so dragging a slider never blocks the UI and
never floods PipeWire with updates.
"""

from __future__ import annotations

import threading
from typing import Callable

from gi.repository import GLib

from .. import paths
from ..engine import devices
from ..engine.mic import MicEngine
from ..engine.service import ApplyResult, Engine
from ..model import Profile

DEBOUNCE_MS = 120


class Controller:
    def __init__(self) -> None:
        self.profile = Profile.load(paths.profile_path())
        self.engine = Engine()
        self.mic = MicEngine()
        self.sinks: list[devices.Sink] = []
        self.last_result: ApplyResult | None = None
        self.last_mic_result: ApplyResult | None = None
        self._status_listeners: list[Callable[[ApplyResult], None]] = []
        self._mic_listeners: list[Callable[[ApplyResult], None]] = []
        self._sinks_listeners: list[Callable[[], None]] = []
        self._profile_listeners: list[Callable[[], None]] = []
        self._timer = 0
        self._busy = False
        self._pending = False

    # ---- listeners --------------------------------------------------------

    def on_status(self, cb: Callable[[ApplyResult], None]) -> None:
        self._status_listeners.append(cb)

    def on_mic_status(self, cb: Callable[[ApplyResult], None]) -> None:
        self._mic_listeners.append(cb)

    def on_sinks(self, cb: Callable[[], None]) -> None:
        self._sinks_listeners.append(cb)

    def on_profile_replaced(self, cb: Callable[[], None]) -> None:
        self._profile_listeners.append(cb)

    # ---- profile changes --------------------------------------------------

    def changed(self) -> None:
        """Call after any edit to ``self.profile``."""
        if self._timer:
            GLib.source_remove(self._timer)
        self._timer = GLib.timeout_add(DEBOUNCE_MS, self._flush)

    def replace_profile(self, profile: Profile) -> None:
        self.profile = profile
        for cb in self._profile_listeners:
            cb()
        self.changed()

    def _flush(self) -> bool:
        self._timer = 0
        self.profile.save(paths.profile_path())
        self.apply()
        return GLib.SOURCE_REMOVE

    def apply(self) -> None:
        if self._busy:
            self._pending = True
            return
        self._busy = True
        snapshot = Profile.from_dict(self.profile.to_dict())

        def work() -> None:
            try:
                result = self.engine.apply(snapshot)
            except Exception as exc:  # report, never crash the UI
                result = ApplyResult("error", str(exc))
            # The microphone is its own service: neither one failing or
            # restarting touches the other.
            try:
                mic_result = self.mic.apply(snapshot)
            except Exception as exc:
                mic_result = ApplyResult("error", str(exc))
            GLib.idle_add(self._applied, result, mic_result)

        threading.Thread(target=work, daemon=True).start()

    def _applied(self, result: ApplyResult, mic_result: ApplyResult) -> bool:
        self._busy = False
        self.last_result = result
        self.last_mic_result = mic_result
        for cb in self._status_listeners:
            cb(result)
        for cb in self._mic_listeners:
            cb(mic_result)
        if self._pending:
            self._pending = False
            self.apply()
        return GLib.SOURCE_REMOVE

    # ---- devices ----------------------------------------------------------

    def refresh_sinks(self, then: Callable[[], None] | None = None) -> None:
        def work() -> None:
            sinks = devices.list_sinks()
            GLib.idle_add(self._got_sinks, sinks, then)

        threading.Thread(target=work, daemon=True).start()

    def _got_sinks(self, sinks, then) -> bool:
        self.sinks = sinks
        if not self.profile.output_device:
            guess = devices.guess_main_device(sinks)
            if guess:
                self.profile.output_device = guess.name
                self.changed()
        for cb in self._sinks_listeners:
            cb()
        if then:
            then()
        return GLib.SOURCE_REMOVE

    def sink_label(self, name: str | None) -> str:
        for s in self.sinks:
            if s.name == name:
                return s.label
        return name or "None"

    # ---- one-shot actions -------------------------------------------------

    def run_async(self, fn: Callable[[], object], done: Callable[[object], None] | None = None) -> None:
        def work() -> None:
            try:
                res = fn()
            except Exception as exc:
                res = exc
            if done:
                GLib.idle_add(lambda: (done(res), GLib.SOURCE_REMOVE)[1])

        threading.Thread(target=work, daemon=True).start()
