"""Start in the tray at login, through the desktop's Background portal.

The portal writes the autostart entry, so this needs no access to the host's
autostart folder. It has no way to ask whether the entry exists, so the last
answer is remembered in ``app.json``.
"""

from __future__ import annotations

import json
from typing import Callable

from gi.repository import Gio, GLib

from .. import paths

PORTAL = "org.freedesktop.portal.Desktop"


def is_enabled() -> bool:
    try:
        return json.loads(paths.app_settings_path().read_text()).get("autostart") is True
    except (OSError, ValueError, AttributeError):
        return False


def _remember(enabled: bool) -> None:
    path = paths.app_settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"autostart": enabled}) + "\n")


def set_enabled(bus: Gio.DBusConnection, enabled: bool, done: Callable[[str | None], None]) -> None:
    """Ask the portal; ``done`` gets an error message, or ``None`` if it worked."""
    token = f"surroundtuner{GLib.random_int()}"
    sender = bus.get_unique_name()[1:].replace(".", "_")
    request = f"/org/freedesktop/portal/desktop/request/{sender}/{token}"
    subscription = 0

    def finish(error: str | None) -> None:
        bus.signal_unsubscribe(subscription)
        done(error)

    def response(_bus, _sender, _path, _iface, _signal, params) -> None:
        code, results = params.unpack()
        if code != 0 or bool(results.get("autostart")) != enabled:
            finish("The desktop refused to change the login setting")
            return
        _remember(enabled)
        finish(None)

    def called(conn, result) -> None:
        try:
            conn.call_finish(result)
        except GLib.Error as exc:
            finish(exc.message)

    subscription = bus.signal_subscribe(PORTAL, "org.freedesktop.portal.Request", "Response", request,
                                        None, Gio.DBusSignalFlags.NONE, response)
    options = {
        "handle_token": GLib.Variant("s", token),
        "reason": GLib.Variant("s", "Show Surround Tuner in the system tray at login"),
        "autostart": GLib.Variant("b", enabled),
        "commandline": GLib.Variant("as", ["surround-tuner", "--background"]),
        "dbus-activatable": GLib.Variant("b", False),
    }
    bus.call(PORTAL, "/org/freedesktop/portal/desktop", "org.freedesktop.portal.Background",
             "RequestBackground", GLib.Variant("(sa{sv})", ("", options)), None,
             Gio.DBusCallFlags.NONE, -1, None, called)
