"""Turn the phone remote on, pair phones and remove them."""

from __future__ import annotations

import time

from gi.repository import Adw, Gdk, GLib, Gtk

from ...remote import net
from ...remote.pairing import Phone
from ..widgets.qr_view import QrView
from .base import Page
from .profiles import SheetDialog


def seen_text(phone: Phone, now: float) -> str:
    age = now - phone.last_seen
    if age < 900:
        return "Used just now"
    if age < 3600:
        return f"Used {int(age // 60)} minutes ago"
    if age < 86400:
        hours = int(age // 3600)
        return f"Used {hours} hour{'s' if hours != 1 else ''} ago"
    days = int(age // 86400)
    return f"Used {days} day{'s' if days != 1 else ''} ago"


class PairDialog(SheetDialog):
    def __init__(self, page: "PhoneRemotePage", address: str) -> None:
        super().__init__("Pair a phone", 600)
        self.pairing = page.session.pairing
        self.before = {p.id for p in self.pairing.phones()}
        self.address = address
        self.owner = page

        self.stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE, vhomogeneous=False)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        lead = Gtk.Label(label="Scan this with your phone's camera", wrap=True, justify=Gtk.Justification.CENTER)
        lead.add_css_class("title-3")
        box.append(lead)
        self.qr = QrView()
        box.append(self.qr)
        hint = Gtk.Label(label="Your phone must be on the same Wi-Fi as this PC.", wrap=True,
                         justify=Gtk.Justification.CENTER)
        hint.add_css_class("dim-label")
        box.append(hint)
        manual = Gtk.Label(label="Or open this address and type the code:", margin_top=6)
        box.append(manual)
        self.url = Gtk.Label()
        self.url.add_css_class("heading")
        box.append(self.url)
        self.code = Gtk.Label()
        self.code.add_css_class("pair-code")
        box.append(self.code)
        self.left = Gtk.Label()
        self.left.add_css_class("dim-label")
        self.left.add_css_class("numeric")
        box.append(self.left)
        self.stack.add_named(box, "pair")

        self.done_page = Adw.StatusPage(icon_name="st-phone-symbolic", title="Phone paired")
        close = Gtk.Button(label="Done", halign=Gtk.Align.CENTER)
        close.add_css_class("pill")
        close.add_css_class("suggested-action")
        close.connect("clicked", lambda _b: self.close())
        self.done_page.set_child(close)
        self.stack.add_named(self.done_page, "done")

        expired = Adw.StatusPage(icon_name="st-phone-symbolic", title="The code has expired",
                                 description="Codes stop working after a few minutes, or after several wrong tries.")
        again = Gtk.Button(label="New code", halign=Gtk.Align.CENTER)
        again.add_css_class("pill")
        again.connect("clicked", lambda _b: self._open())
        expired.set_child(again)
        self.stack.add_named(expired, "expired")

        g = Adw.PreferencesGroup()
        g.add(self.stack)
        self.page.add(g)
        self._open()
        self._timer = GLib.timeout_add(500, self._tick)
        self.connect("closed", self._closed)

    def _open(self) -> None:
        window = self.pairing.open_window()
        base = f"http://{self.address}:{self.owner.session.pairing.settings.port}"
        # The part after # stays on the phone: browsers don't send it.
        self.qr.set_text(f"{base}/#{window.secret}")
        self.url.set_label(base)
        self.code.set_label(f"{window.code[:3]} {window.code[3:]}")
        self.stack.set_visible_child_name("pair")
        self._show_left(window)

    def _show_left(self, window) -> None:
        left = max(0, int(window.ends_at - time.time()))
        self.left.set_label(f"Works for {left // 60}:{left % 60:02d}")

    def _tick(self) -> bool:
        if self.stack.get_visible_child_name() != "pair":
            return GLib.SOURCE_CONTINUE
        new = [p for p in self.pairing.phones() if p.id not in self.before]
        window = self.pairing.window
        if new:
            self.done_page.set_description(f"“{new[-1].name}” can now control the sound.")
            self.stack.set_visible_child_name("done")
        elif window is None:
            self.stack.set_visible_child_name("expired")
        else:
            self._show_left(window)
        return GLib.SOURCE_CONTINUE

    def _closed(self, _d) -> None:
        GLib.source_remove(self._timer)
        self.pairing.close_window()


class PhoneRemotePage(Page):
    page_id = "remote"
    page_title = "Phone remote"
    page_icon = "st-phone-symbolic"

    def __init__(self, ctl, session, background) -> None:
        super().__init__(ctl)
        self.session = session
        self.background = background
        self.addresses: list[str] = []
        self.firewall = net.FIREWALL_UNKNOWN
        self._checked: tuple | None = None

        g = Adw.PreferencesGroup(
            title="Phone remote",
            description="Change the volume, profile and night mode from the couch. It opens in your phone's "
                        "browser, so there is no app to install.",
        )
        self.enable = Adw.SwitchRow(title="Allow paired phones to control the sound")
        self.enable.set_subtitle_lines(0)
        self.enable.connect("notify::active", self._toggled)
        g.add(self.enable)
        self.address_row = Adw.ActionRow(title="Address", use_markup=False)
        self.address_row.set_subtitle_selectable(True)
        self.address_row.add_css_class("property")
        copy = Gtk.Button(icon_name="edit-copy-symbolic", tooltip_text="Copy", valign=Gtk.Align.CENTER)
        copy.add_css_class("flat")
        copy.connect("clicked", self._copy)
        self.copy_button = copy
        self.address_row.add_suffix(copy)
        g.add(self.address_row)
        self.firewall_row = self.button_row(
            "The firewall is blocking phones", "Let devices on your network reach this port. "
            "Asks for your password", "Allow", self._open_firewall, css="suggested-action")
        self.firewall_row.set_subtitle_lines(0)
        self.firewall_row.add_prefix(Gtk.Image.new_from_icon_name("dialog-warning-symbolic"))
        g.add(self.firewall_row)
        self.add(g)

        self.phones_group = Adw.PreferencesGroup(title="Paired phones")
        self.pair = Gtk.Button(valign=Gtk.Align.CENTER)
        self.pair.set_child(Adw.ButtonContent(icon_name="list-add-symbolic", label="Pair a phone"))
        self.pair.connect("clicked", self._pair)
        self.phones_group.set_header_suffix(self.pair)
        self.add(self.phones_group)
        self._phone_rows: list[Gtk.Widget] = []

        more = Adw.PreferencesGroup(title="Good to know")
        port_adj = Gtk.Adjustment(lower=1024, upper=65535, step_increment=1, page_increment=100,
                                  value=session.pairing.settings.port)
        self.port_row = Adw.SpinRow(title="Port", subtitle="Only change it if something else uses it",
                                    adjustment=port_adj)
        self._port_timer = 0
        port_adj.connect("value-changed", self._port_changed)
        for title, subtitle in (
            ("Put it on your home screen", "In Chrome on Android: menu, then Add to Home screen."),
            ("Who can use it", "Only phones you pair here, and only from your home network. They can change "
                               "the sound and nothing else. The connection isn't encrypted, so use it on Wi-Fi "
                               "you trust."),
            ("If the address changes", "Routers sometimes give the PC a new address. Reserve its address in "
                                       "the router, or pair the phone again."),
        ):
            more.add(Adw.ActionRow(title=title, subtitle=subtitle, subtitle_lines=0))
        more.add(self.port_row)
        self.add(more)

        session.on_change(self.sync)
        background.on_change.append(self.sync)
        self.connect("map", lambda _w: self._check_network(force=True))
        self.sync()

    # ---- showing -----------------------------------------------------------------

    @property
    def settings(self):
        return self.session.pairing.settings

    def _address_text(self) -> str:
        if not self.settings.enabled:
            return "Off"
        if self.session.server_error:
            return self.session.server_error
        if not self.addresses:
            return "This PC isn't connected to a home network"
        return f"http://{self.addresses[0]}:{self.settings.port}"

    def sync(self) -> None:
        on = self.settings.enabled
        self._loading = True
        try:
            self.enable.set_active(on)
        finally:
            self._loading = False
        self.enable.set_subtitle(
            "Off. Nothing on your network can reach this PC through Surround Tuner" if not on
            else "Keeps working when this window is closed" if self.background.available
            else "Works while this window is open")
        self.address_row.set_visible(on)
        self.address_row.set_subtitle(self._address_text())
        self.copy_button.set_visible(bool(self.addresses) and not self.session.server_error)
        self.firewall_row.set_visible(on and self.firewall == net.FIREWALL_BLOCKED)
        self.pair.set_sensitive(on and self.session.server_running and bool(self.addresses))
        self._fill_phones()
        if on:
            self._check_network()

    def _fill_phones(self) -> None:
        for row in self._phone_rows:
            self.phones_group.remove(row)
        self._phone_rows = []
        phones = self.session.pairing.phones()
        now = time.time()
        for phone in phones:
            row = Adw.ActionRow(title=phone.name, subtitle=seen_text(phone, now), use_markup=False)
            row.add_prefix(Gtk.Image.new_from_icon_name("st-phone-symbolic"))
            b = Gtk.Button(label="Remove", valign=Gtk.Align.CENTER)
            b.add_css_class("flat")
            b.connect("clicked", lambda _b, i=phone.id: self.session.pairing.remove(i))
            row.add_suffix(b)
            self._phone_rows.append(row)
        if not phones:
            self._phone_rows.append(Adw.ActionRow(
                title="No phones yet",
                subtitle="Press “Pair a phone” and scan the code" if self.settings.enabled
                else "Turn the remote on first"))
        for row in self._phone_rows:
            self.phones_group.add(row)

    def _check_network(self, force: bool = False) -> None:
        key = (self.settings.enabled, self.settings.port)
        if not self.settings.enabled or (key == self._checked and not force):
            return
        self._checked = key
        port = self.settings.port

        def done(res: object) -> None:
            if isinstance(res, Exception):
                return
            self.addresses, self.firewall = res
            self.sync()

        self.ctl.run_async(lambda: (net.home_addresses(), net.firewall_state(port)), done)

    # ---- actions -----------------------------------------------------------------

    def _toggled(self, row, _p) -> None:
        if not self._loading:
            self.session.set_remote(row.get_active())

    def _port_changed(self, adj) -> None:
        # Wait until the number is finished before moving the server.
        if self._port_timer:
            GLib.source_remove(self._port_timer)

        def apply() -> bool:
            self._port_timer = 0
            self.session.set_port(int(adj.get_value()))
            return GLib.SOURCE_REMOVE

        self._port_timer = GLib.timeout_add(1200, apply)

    def _copy(self, _b) -> None:
        Gdk.Display.get_default().get_clipboard().set(self._address_text())
        self.get_root().toast("Address copied")

    def _pair(self, _b) -> None:
        PairDialog(self, self.addresses[0]).present(self)

    def _open_firewall(self) -> None:
        port = self.settings.port

        def done(ok: object) -> None:
            root = self.get_root()
            if ok is True:
                root.toast("Phones can reach this PC now")
            else:
                command = " && ".join(" ".join(["sudo", *argv]) for argv in net.firewall_commands(port))
                root.toast("Couldn't change the firewall", "Copy command",
                           lambda: Gdk.Display.get_default().get_clipboard().set(command))
            self._check_network(force=True)

        self.ctl.run_async(lambda: net.open_firewall(port), done)
