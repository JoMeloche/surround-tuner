"""System tray icon, using the StatusNotifierItem and dbusmenu D-Bus protocols.

KDE Plasma and most other desktops show these; GNOME needs the AppIndicator
extension. GTK 4 has no tray support and the usual libraries need GTK 3, so
this speaks the two protocols directly through Gio.
"""

from __future__ import annotations

from typing import Callable

from gi.repository import Gio, GLib

from .. import paths
from .tray_menu import Item

WATCHER = "org.kde.StatusNotifierWatcher"
ITEM_IFACE = "org.kde.StatusNotifierItem"
MENU_IFACE = "com.canonical.dbusmenu"
ITEM_PATH = "/StatusNotifierItem"
MENU_PATH = "/MenuBar"

ITEM_XML = f"""
<node><interface name="{ITEM_IFACE}">
  <property name="Category" type="s" access="read"/>
  <property name="Id" type="s" access="read"/>
  <property name="Title" type="s" access="read"/>
  <property name="Status" type="s" access="read"/>
  <property name="IconName" type="s" access="read"/>
  <property name="ToolTip" type="(sa(iiay)ss)" access="read"/>
  <property name="ItemIsMenu" type="b" access="read"/>
  <property name="Menu" type="o" access="read"/>
  <method name="Activate"><arg type="i" direction="in"/><arg type="i" direction="in"/></method>
  <method name="SecondaryActivate"><arg type="i" direction="in"/><arg type="i" direction="in"/></method>
  <method name="ContextMenu"><arg type="i" direction="in"/><arg type="i" direction="in"/></method>
  <method name="Scroll"><arg type="i" direction="in"/><arg type="s" direction="in"/></method>
  <method name="ProvideXdgActivationToken"><arg type="s" direction="in"/></method>
  <signal name="NewToolTip"/>
</interface></node>"""

MENU_XML = f"""
<node><interface name="{MENU_IFACE}">
  <property name="Version" type="u" access="read"/>
  <property name="TextDirection" type="s" access="read"/>
  <property name="Status" type="s" access="read"/>
  <property name="IconThemePath" type="as" access="read"/>
  <method name="GetLayout">
    <arg type="i" direction="in"/><arg type="i" direction="in"/><arg type="as" direction="in"/>
    <arg type="u" direction="out"/><arg type="(ia{{sv}}av)" direction="out"/>
  </method>
  <method name="GetGroupProperties">
    <arg type="ai" direction="in"/><arg type="as" direction="in"/><arg type="a(ia{{sv}})" direction="out"/>
  </method>
  <method name="GetProperty">
    <arg type="i" direction="in"/><arg type="s" direction="in"/><arg type="v" direction="out"/>
  </method>
  <method name="Event">
    <arg type="i" direction="in"/><arg type="s" direction="in"/>
    <arg type="v" direction="in"/><arg type="u" direction="in"/>
  </method>
  <method name="EventGroup">
    <arg type="a(isvu)" direction="in"/><arg type="ai" direction="out"/>
  </method>
  <method name="AboutToShow"><arg type="i" direction="in"/><arg type="b" direction="out"/></method>
  <method name="AboutToShowGroup">
    <arg type="ai" direction="in"/><arg type="ai" direction="out"/><arg type="ai" direction="out"/>
  </method>
  <signal name="LayoutUpdated"><arg type="u"/><arg type="i"/></signal>
</interface></node>"""


def _variant(value: object) -> GLib.Variant:
    kind = "b" if isinstance(value, bool) else "i" if isinstance(value, int) else "s"
    return GLib.Variant(kind, value)


def _props(item: Item) -> dict[str, GLib.Variant]:
    return {k: _variant(v) for k, v in item.properties().items()}


class Tray:
    """The icon and its menu.

    ``items`` and ``tooltip`` are read whenever the desktop asks, so callers
    only need to call :meth:`update` after something changed. ``active`` tells
    whether a tray accepted the icon.
    """

    def __init__(self, connection: Gio.DBusConnection, items: Callable[[], list[Item]],
                 tooltip: Callable[[], str], on_open: Callable[[str | None], None],
                 on_item: Callable[[int], None], on_active: Callable[[bool], None]) -> None:
        self._bus = connection
        self._items = items
        self._tooltip = tooltip
        self._on_open = on_open
        self._on_item = on_item
        self._on_active = on_active
        self._token: str | None = None
        self._revision = 1
        self.active = False
        self._objects = [
            connection.register_object(path, Gio.DBusNodeInfo.new_for_xml(xml).interfaces[0],
                                       call, get, None)
            for path, xml, call, get in (
                (ITEM_PATH, ITEM_XML, self._item_call, self._item_get),
                (MENU_PATH, MENU_XML, self._menu_call, self._menu_get),
            )
        ]
        # Also registers again when the desktop's panel restarts.
        self._watch = Gio.bus_watch_name_on_connection(
            connection, WATCHER, Gio.BusNameWatcherFlags.NONE, self._appeared, self._vanished)

    def close(self) -> None:
        Gio.bus_unwatch_name(self._watch)
        for obj in self._objects:
            self._bus.unregister_object(obj)
        self._objects = []

    def update(self) -> None:
        self._revision += 1
        self._bus.emit_signal(None, MENU_PATH, MENU_IFACE, "LayoutUpdated",
                              GLib.Variant("(ui)", (self._revision, 0)))
        self._bus.emit_signal(None, ITEM_PATH, ITEM_IFACE, "NewToolTip", None)

    # ---- registering ----------------------------------------------------------

    def _appeared(self, bus, _name, _owner) -> None:
        bus.call(WATCHER, "/StatusNotifierWatcher", WATCHER, "RegisterStatusNotifierItem",
                 GLib.Variant("(s)", (ITEM_PATH,)), None, Gio.DBusCallFlags.NONE, -1, None,
                 self._registered)

    def _registered(self, bus, result) -> None:
        try:
            bus.call_finish(result)
        except GLib.Error:
            self._set_active(False)
        else:
            self._set_active(True)

    def _vanished(self, _bus, _name) -> None:
        self._set_active(False)

    def _set_active(self, active: bool) -> None:
        self.active = active
        self._on_active(active)

    # ---- icon -------------------------------------------------------------------

    def _item_get(self, _bus, _sender, _path, _iface, name):
        return {
            "Category": lambda: GLib.Variant("s", "Hardware"),
            "Id": lambda: GLib.Variant("s", paths.APP_ID),
            "Title": lambda: GLib.Variant("s", "Surround Tuner"),
            "Status": lambda: GLib.Variant("s", "Active"),
            "IconName": lambda: GLib.Variant("s", f"{paths.APP_ID}-symbolic"),
            "ToolTip": lambda: GLib.Variant("(sa(iiay)ss)", ("", [], "Surround Tuner", self._tooltip())),
            "ItemIsMenu": lambda: GLib.Variant("b", False),
            "Menu": lambda: GLib.Variant("o", MENU_PATH),
        }[name]()

    def _item_call(self, _bus, _sender, _path, _iface, method, params, invocation) -> None:
        invocation.return_value(None)
        if method == "ProvideXdgActivationToken":
            # Wayland only lets us raise the window with this token.
            self._token = params.unpack()[0]
        elif method in ("Activate", "SecondaryActivate"):
            self._open()

    def _open(self) -> None:
        token, self._token = self._token, None
        self._on_open(token)

    # ---- menu -------------------------------------------------------------------

    def _menu_get(self, _bus, _sender, _path, _iface, name):
        return {
            "Version": lambda: GLib.Variant("u", 3),
            "TextDirection": lambda: GLib.Variant("s", "ltr"),
            "Status": lambda: GLib.Variant("s", "normal"),
            "IconThemePath": lambda: GLib.Variant("as", []),
        }[name]()

    def _menu_call(self, _bus, _sender, _path, _iface, method, params, invocation) -> None:
        args = params.unpack()
        clicked: list[int] = []
        reply = None
        if method == "GetLayout":
            reply = GLib.Variant("(u(ia{sv}av))", (self._revision, self._layout(args[0], args[1])))
        elif method == "GetGroupProperties":
            rows = [(i.id, _props(i)) for i in self._items() if not args[0] or i.id in args[0]]
            reply = GLib.Variant("(a(ia{sv}))", (rows,))
        elif method == "GetProperty":
            value = next((_props(i).get(args[1]) for i in self._items() if i.id == args[0]), None)
            if value is None:
                invocation.return_dbus_error("org.freedesktop.DBus.Error.InvalidArgs", "No such property")
                return
            reply = GLib.Variant("(v)", (value,))
        elif method == "Event":
            clicked = [args[0]] if args[1] == "clicked" else []
        elif method == "EventGroup":
            clicked = [event[0] for event in args[0] if event[1] == "clicked"]
            reply = GLib.Variant("(ai)", ([],))
        elif method == "AboutToShow":
            reply = GLib.Variant("(b)", (False,))
        elif method == "AboutToShowGroup":
            reply = GLib.Variant("(aiai)", ([], []))
        invocation.return_value(reply)
        for item_id in clicked:
            # Answer the desktop first: an item may quit the app.
            GLib.idle_add(self._clicked, item_id)

    def _clicked(self, item_id: int) -> bool:
        self._on_item(item_id)
        return GLib.SOURCE_REMOVE

    def _layout(self, parent: int, depth: int):
        if parent != 0:
            item = next((i for i in self._items() if i.id == parent), None)
            return (parent, _props(item) if item else {}, [])
        children = [] if depth == 0 else [
            GLib.Variant("(ia{sv}av)", (i.id, _props(i), [])) for i in self._items()
        ]
        return (0, {"children-display": GLib.Variant("s", "submenu")}, children)
