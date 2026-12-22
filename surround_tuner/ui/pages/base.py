"""Base class for settings pages, with helpers that bind rows to the profile."""

from __future__ import annotations

from typing import Callable

from gi.repository import Adw, Gtk

from ..controller import Controller


class Page(Adw.PreferencesPage):
    page_id = ""
    page_title = ""
    page_icon = ""

    def __init__(self, ctl: Controller) -> None:
        super().__init__()
        self.ctl = ctl
        self._syncs: list[Callable[[], None]] = []
        self._loading = False
        ctl.on_profile_replaced(self.refresh)

    @property
    def profile(self):
        return self.ctl.profile

    # ---- syncing ------------------------------------------------------------

    def refresh(self) -> None:
        """Re-read every bound row from the profile."""
        self._loading = True
        try:
            for sync in self._syncs:
                sync()
        finally:
            self._loading = False
        self.after_change()

    def after_change(self) -> None:
        """Hook for pages that redraw something when values change."""

    def _commit(self, setter: Callable[[object], None], value: object) -> None:
        if self._loading:
            return
        setter(value)
        self.ctl.changed()
        self.after_change()

    # ---- row helpers ----------------------------------------------------------

    def spin(self, title: str, subtitle: str, lo: float, hi: float, step: float, digits: int,
             get: Callable[[], float], set: Callable[[float], None],
             syncs: list | None = None) -> Adw.SpinRow:
        adj = Gtk.Adjustment(lower=lo, upper=hi, step_increment=step, page_increment=step * 10)
        row = Adw.SpinRow(title=title, subtitle=subtitle, adjustment=adj, digits=digits)
        row.set_numeric(True)
        adj.connect("value-changed", lambda a: self._commit(set, a.get_value()))

        def sync() -> None:
            adj.set_value(get())

        (syncs if syncs is not None else self._syncs).append(sync)
        sync()
        return row

    def slider(self, title: str, subtitle: str, get: Callable[[], float],
               set: Callable[[float], None], syncs: list | None = None) -> Adw.ActionRow:
        """A 0–100 % slider row; the value is stored as 0–1."""
        row = Adw.ActionRow(title=title, subtitle=subtitle)
        adj = Gtk.Adjustment(lower=0, upper=100, step_increment=1, page_increment=10)
        scale = Gtk.Scale(adjustment=adj, draw_value=False, hexpand=True, valign=Gtk.Align.CENTER)
        scale.set_size_request(150, -1)
        for mark in (0, 50, 100):
            scale.add_mark(mark, Gtk.PositionType.BOTTOM, None)
        value = Gtk.Label(width_chars=5, xalign=1)
        value.add_css_class("numeric")
        value.add_css_class("dim-label")
        row.add_suffix(scale)
        row.add_suffix(value)

        def changed(a) -> None:
            value.set_label(f"{a.get_value():.0f} %")
            self._commit(set, round(a.get_value()) / 100)

        adj.connect("value-changed", changed)

        def sync() -> None:
            adj.set_value(round(get() * 100))
            value.set_label(f"{adj.get_value():.0f} %")

        (syncs if syncs is not None else self._syncs).append(sync)
        sync()
        return row

    def switch(self, title: str, subtitle: str, get: Callable[[], bool],
               set: Callable[[bool], None], syncs: list | None = None) -> Adw.SwitchRow:
        row = Adw.SwitchRow(title=title, subtitle=subtitle)
        row.connect("notify::active", lambda r, _p: self._commit(set, r.get_active()))

        def sync() -> None:
            row.set_active(bool(get()))

        (syncs if syncs is not None else self._syncs).append(sync)
        sync()
        return row

    def combo(self, title: str, subtitle: str, options: list[tuple[object, str]],
              get: Callable[[], object], set: Callable[[object], None],
              syncs: list | None = None) -> Adw.ComboRow:
        model = Gtk.StringList.new([label for _, label in options])
        row = Adw.ComboRow(title=title, subtitle=subtitle, model=model)
        values = [v for v, _ in options]

        def changed(r, _p) -> None:
            i = r.get_selected()
            if 0 <= i < len(values):
                self._commit(set, values[i])

        row.connect("notify::selected", changed)

        def sync() -> None:
            current = get()
            row.set_selected(values.index(current) if current in values else 0)

        (syncs if syncs is not None else self._syncs).append(sync)
        sync()
        return row

    @staticmethod
    def button_row(title: str, subtitle: str, label: str, on_click: Callable[[], None],
                   icon: str | None = None, css: str | None = None) -> Adw.ActionRow:
        row = Adw.ActionRow(title=title, subtitle=subtitle)
        button = Gtk.Button(valign=Gtk.Align.CENTER)
        if icon:
            content = Adw.ButtonContent(icon_name=icon, label=label)
            button.set_child(content)
        else:
            button.set_label(label)
        if css:
            button.add_css_class(css)
        button.connect("clicked", lambda _b: on_click())
        row.add_suffix(button)
        return row
