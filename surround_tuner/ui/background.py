"""Keep the background process on exactly while auto-switch or the phone
remote needs it."""

from __future__ import annotations

from typing import Callable

from gi.repository import Gio, GLib

from .. import agent, paths
from ..session import Session
from . import autostart
from .controller import Controller


class Background:
    def __init__(self, ctl: Controller, session: Session) -> None:
        self.ctl = ctl
        self.session = session
        # False when there is no systemd: things then stop with the window.
        self.available = True
        self.on_change: list[Callable[[], None]] = []
        self._wanted: bool | None = None
        self._busy = False
        session.on_change(self.sync)
        ctl.on_store(self.sync)
        self.sync()

    def sync(self) -> None:
        wanted = self.session.needed_in_background
        if self._busy or wanted == self._wanted:
            return
        asked_before = self._wanted is not None
        self._wanted = wanted
        self._busy = True

        def done(ok: object) -> None:
            self._busy = False
            self.available = ok is True or not wanted
            for cb in self.on_change:
                cb()
            self.sync()  # it may have changed meanwhile

        self.ctl.run_async(lambda: agent.set_background(wanted), done)
        if wanted and asked_before:
            self._ask_portal()

    def _ask_portal(self) -> None:
        """Tell the desktop that this Flatpak may run without a window, so it
        doesn't offer to stop it."""
        # With "Show in tray at login" on, the desktop has agreed already, and
        # asking again without autostart would remove that login entry.
        if not paths.in_flatpak() or autostart.is_enabled():
            return
        try:
            bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
            options = {
                "reason": GLib.Variant("s", "Switch profiles automatically and answer the phone remote"),
                "autostart": GLib.Variant("b", False),
            }
            bus.call("org.freedesktop.portal.Desktop", "/org/freedesktop/portal/desktop",
                     "org.freedesktop.portal.Background", "RequestBackground",
                     GLib.Variant("(sa{sv})", ("", options)), None, Gio.DBusCallFlags.NONE, -1, None, None)
        except GLib.Error:
            pass
