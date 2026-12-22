"""What keeps working next to the settings pages: auto-switch and the phone
remote.

The same ``Session`` runs in the app while its window is open and in the
background process while it isn't (see ``ownership.py``). Everything here runs
on the GLib main loop; the monitor and web server threads hand over to it.
"""

from __future__ import annotations

import time
from typing import Any, Callable

from gi.repository import GLib

from . import paths
from .autoswitch import AutoSwitcher
from .engine import host
from .engine.monitor import GraphMonitor, InputListener, Snapshot
from .engine.pwconfig import uses_input
from .profiles import TRIGGER_APP, TV
from .remote.pairing import Pairing
from .remote.server import Hub, RemoteServer, pc_name
from .ui.controller import Controller

# Switches the phone shows, as (key, label, section of the profile). Sections
# this version doesn't have are left out.
TOGGLES = (
    ("night", "Night mode", "night"),
    ("dialogue", "Dialogue boost", "dialogue"),
)
SERVER_RETRY_S = 2
VOLUME_SETTLE_S = 1.0


class Session:
    def __init__(self, ctl: Controller) -> None:
        self.ctl = ctl
        self.pairing = Pairing(paths.remote_path())
        self.switcher = AutoSwitcher(ctl.store.for_trigger, ctl.store.auto_state)
        self.snapshot = Snapshot()
        self.tv_playing = False
        self.server_error = ""
        self._server: RemoteServer | None = None
        self._hub: Hub | None = None
        self._monitor: GraphMonitor | None = None
        self._listener: InputListener | None = None
        self._auto_timer = 0
        self._server_timer = 0
        self._volume_timer = 0
        self._volume_busy = False
        self._volume_wanted: tuple[int, float] | None = None
        self._volume_shown: tuple[float, float] | None = None  # value, until
        self._listeners: list[Callable[[], None]] = []
        self._running = False

    # ---- lifecycle -----------------------------------------------------------------

    def start(self) -> None:
        self._running = True
        self.pairing.on_change = lambda: self._on_main(self._phones_changed)
        self.ctl.on_store(self._store_changed)
        self.ctl.on_switched(self._switched)
        self.ctl.on_profile_replaced(self._changed)
        self.ctl.on_status(lambda _r: self._changed())
        self._monitor = GraphMonitor(lambda snap: self._on_main(self._got_snapshot, snap))
        self._monitor.start()
        self._sync_listener()
        self.sync_server()

    def stop(self) -> None:
        self._running = False
        for timer in (self._auto_timer, self._server_timer, self._volume_timer):
            if timer:
                GLib.source_remove(timer)
        self._auto_timer = self._server_timer = self._volume_timer = 0
        if self._monitor:
            self._monitor.stop()
        if self._listener:
            self._listener.stop()
            self._listener = None
        self._stop_server()

    def on_change(self, cb: Callable[[], None]) -> None:
        """Called when anything a page shows about this session changes."""
        self._listeners.append(cb)

    def _on_main(self, fn: Callable[..., None], *args: Any) -> None:
        def call() -> bool:
            if self._running:
                fn(*args)
            return GLib.SOURCE_REMOVE

        GLib.idle_add(call)

    def _changed(self) -> None:
        if not self._running:
            return
        self._sync_listener()
        self._publish()
        for cb in self._listeners:
            cb()

    @property
    def needed_in_background(self) -> bool:
        """Whether anything should keep running when the window closes."""
        return self.ctl.store.auto.enabled or self.pairing.settings.enabled

    # ---- what is playing -----------------------------------------------------------

    def _got_snapshot(self, snap: Snapshot) -> None:
        old, self.snapshot = self.snapshot, snap
        if self.ctl.store.remember_apps([(app.app, app.label) for app in snap.apps]):
            self.ctl.store.save()
        engine = self.ctl.engine
        if engine.upmix_restart_pending and (set(snap.streams) - set(old.streams) or not snap.pulse_streams):
            # New apps still get the old upmix settings; correct them, or
            # restart pipewire-pulse now that nothing plays.
            profile = self.ctl.profile
            self.ctl.run_async(lambda: engine.push_upmix(profile))
        self._run_auto()
        self._changed()

    def _sync_listener(self) -> None:
        """Listen to the TV input only while a profile depends on it."""
        p = self.ctl.profile
        store = self.ctl.store
        wanted = (p.external_input.device
                  if store.auto.enabled and TV.key in store.trigger_keys() and uses_input(p) else None)
        current = self._listener.device if self._listener else None
        if wanted == current:
            return
        if self._listener:
            self._listener.stop()
            self._listener = None
            self.tv_playing = False
        if wanted:
            listener = InputListener(wanted, lambda on: self._on_main(self._tv_changed, listener, on))
            self._listener = listener
            listener.start()

    def _tv_changed(self, listener: InputListener, playing: bool) -> None:
        if listener is self._listener:
            self.tv_playing = playing
            self._run_auto()
            self._changed()

    # ---- auto-switch ---------------------------------------------------------------

    def active_triggers(self) -> set[str]:
        keys = {f"{TRIGGER_APP}:{name}" for app in self.snapshot.apps for name in app.names}
        if self.tv_playing:
            keys.add(TV.key)
        return keys

    def _run_auto(self) -> None:
        if self._auto_timer:
            GLib.source_remove(self._auto_timer)
            self._auto_timer = 0
        store = self.ctl.store
        auto = store.auto
        if not auto.enabled:
            self.switcher.reset()
        else:
            now = time.monotonic()
            target = self.switcher.update(self.active_triggers(), store.active_id, now, auto.hold_s, auto.go_back)
            wait = self.switcher.next_check(now, auto.hold_s)
            if wait is not None:
                self._auto_timer = GLib.timeout_add(int(wait * 1000) + 50, self._auto_tick)
            if target:
                self.ctl.switch_profile(target, auto=True)
        self._save_auto_state()

    def _auto_tick(self) -> bool:
        self._auto_timer = 0
        self._run_auto()
        return GLib.SOURCE_REMOVE

    def _save_auto_state(self) -> None:
        state = self.switcher.state()
        if state != self.ctl.store.auto_state:
            self.ctl.store.auto_state = state
            self.ctl.store.save()

    def _switched(self, saved, auto: bool) -> None:
        if not auto:
            self.switcher.picked(saved.id)
            self._save_auto_state()

    def _store_changed(self) -> None:
        # Triggers may have changed, but never switch from inside a switch.
        self._on_main(self._run_auto)
        self._changed()

    # ---- volume --------------------------------------------------------------------

    def set_volume(self, level: float) -> None:
        volume = self.snapshot.volume
        if volume is None:
            return
        level = min(1.0, max(0.0, level))
        # Show the new value until PipeWire has caught up.
        self._volume_shown = (level, time.monotonic() + VOLUME_SETTLE_S)
        if self._volume_timer:
            GLib.source_remove(self._volume_timer)
        self._volume_timer = GLib.timeout_add(int(VOLUME_SETTLE_S * 1000) + 50, self._volume_settled)
        self._volume_wanted = (volume.node_id, level)
        self._push_volume()
        self._publish()

    def _volume_settled(self) -> bool:
        self._volume_timer = 0
        self._publish()
        return GLib.SOURCE_REMOVE

    def _push_volume(self) -> None:
        """One change at a time, always ending on the newest value."""
        if self._volume_busy or self._volume_wanted is None:
            return
        node_id, level = self._volume_wanted
        self._volume_wanted = None
        self._volume_busy = True

        def done(_res: object) -> None:
            self._volume_busy = False
            self._push_volume()

        self.ctl.run_async(lambda: host.run(["wpctl", "set-volume", str(node_id), f"{level:.3f}"]), done)

    def set_muted(self, muted: bool) -> None:
        volume = self.snapshot.volume
        if volume is not None:
            self.ctl.run_async(lambda: host.run(["wpctl", "set-mute", str(volume.node_id), "1" if muted else "0"]))

    # ---- phone remote --------------------------------------------------------------

    def set_remote(self, enabled: bool) -> None:
        self.pairing.settings.enabled = enabled
        if not enabled:
            self.pairing.close_window()
        self.pairing.save()
        self.sync_server()
        self._changed()

    def set_port(self, port: int) -> None:
        if port == self.pairing.settings.port:
            return
        self.pairing.settings.port = port
        self.pairing.save()
        self._stop_server()
        self.sync_server()
        self._changed()

    @property
    def server_running(self) -> bool:
        return self._server is not None

    def sync_server(self) -> None:
        if self._server_timer:
            GLib.source_remove(self._server_timer)
            self._server_timer = 0
        settings = self.pairing.settings
        if not settings.enabled or not self._running:
            self._stop_server()
            self.server_error = ""
            return
        if self._server is not None:
            return
        hub = Hub(lambda cmd, args: self._on_main(self._command, cmd, args))
        try:
            self._server = RemoteServer(self.pairing, hub, settings.port)
        except OSError as exc:
            # Often just the other process letting go of the port.
            self.server_error = f"Port {settings.port} is not available ({exc.strerror or exc})"
            self._server_timer = GLib.timeout_add_seconds(SERVER_RETRY_S, self._retry_server)
            return
        self.server_error = ""
        self._hub = hub
        self._publish()
        self._server.start()

    def _retry_server(self) -> bool:
        self._server_timer = 0
        self.sync_server()
        self._changed()
        return GLib.SOURCE_REMOVE

    def _stop_server(self) -> None:
        server, self._server, self._hub = self._server, None, None
        if server is not None:
            server.stop()

    def _phones_changed(self) -> None:
        if self._hub:
            self._hub.wake()
        self._changed()

    def state(self) -> dict[str, Any]:
        """What phones see."""
        p = self.ctl.profile
        store = self.ctl.store
        volume = self.snapshot.volume
        level = volume.level if volume else None
        if self._volume_shown and time.monotonic() < self._volume_shown[1]:
            level = self._volume_shown[0]
        playing = [app.label for app in self.snapshot.apps]
        if self.tv_playing:
            playing.append("TV input")
        return {
            "pc": pc_name(),
            "power": p.enabled,
            "volume": {"level": level, "muted": volume.muted} if volume else None,
            "active": store.active_id,
            "auto": store.auto.enabled,
            "playing": playing,
            "profiles": [{"id": s.id, "name": s.name, "icon": s.icon} for s in store.profiles],
            "toggles": [{"key": key, "label": label, "on": bool(getattr(p, section).enabled)}
                        for key, label, section in TOGGLES
                        if hasattr(p, section) and getattr(self.ctl.engine, "modes_available", True)],
        }

    def _publish(self) -> None:
        if self._hub:
            self._hub.publish(self.state())

    def _command(self, cmd: str, args: dict[str, Any]) -> None:
        if cmd == "volume":
            self.set_volume(args["value"])
        elif cmd == "mute":
            self.set_muted(args["on"])
        elif cmd == "profile":
            self.ctl.switch_profile(args["id"])
        elif cmd == "auto":
            self.ctl.store.auto.enabled = args["on"]
            self.ctl.store_changed()
        elif cmd == "toggle":
            section = next((s for key, _label, s in TOGGLES if key == args["key"]), None)
            target = getattr(self.ctl.profile, section, None) if section else None
            if target is not None and target.enabled != args["on"]:
                target.enabled = args["on"]
                # Refreshes the pages too, and applies the change.
                self.ctl.replace_profile(self.ctl.profile)
