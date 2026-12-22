"""The profile switcher in the header bar, on every page."""

from __future__ import annotations

from typing import Callable

from gi.repository import Gtk

from .controller import Controller


def profile_icon(key: str) -> str:
    return f"st-profile-{key}-symbolic"


class ProfileMenu(Gtk.MenuButton):
    def __init__(self, ctl: Controller, manage: Callable[[], None]) -> None:
        super().__init__(tooltip_text="Switch profile")
        self.ctl = ctl
        content = Gtk.Box(spacing=8)
        self.icon = Gtk.Image()
        self.label = Gtk.Label(ellipsize=3, max_width_chars=18)
        content.append(self.icon)
        content.append(self.label)
        content.append(Gtk.Image.new_from_icon_name("pan-down-symbolic"))
        self.set_child(content)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self.list.add_css_class("profile-menu")
        self.list.connect("row-activated", self._activated)
        scroll = Gtk.ScrolledWindow(child=self.list, propagate_natural_height=True, max_content_height=420,
                                    hscrollbar_policy=Gtk.PolicyType.NEVER, min_content_width=230)
        box.append(scroll)
        box.append(Gtk.Separator(margin_top=4, margin_bottom=4))
        button = Gtk.Button(label="Manage profiles")
        button.add_css_class("flat")
        button.connect("clicked", lambda _b: (self.popdown(), manage()))
        box.append(button)
        self.set_popover(Gtk.Popover(child=box))
        ctl.on_store(self.refresh)
        self.refresh()

    def refresh(self) -> None:
        store = self.ctl.store
        self.icon.set_from_icon_name(profile_icon(store.active.icon))
        self.label.set_label(store.active.name)
        self.update_property([Gtk.AccessibleProperty.LABEL], [f"Profile: {store.active.name}"])
        self.list.remove_all()
        for saved in store.profiles:
            row = Gtk.Box(spacing=12, margin_top=8, margin_bottom=8, margin_start=6, margin_end=6)
            row.append(Gtk.Image.new_from_icon_name(profile_icon(saved.icon)))
            row.append(Gtk.Label(label=saved.name, xalign=0, hexpand=True, ellipsize=3))
            check = Gtk.Image.new_from_icon_name("object-select-symbolic")
            check.set_opacity(1 if saved.id == store.active_id else 0)
            row.append(check)
            self.list.append(row)

    def _activated(self, _list, row) -> None:
        saved = self.ctl.store.profiles[row.get_index()]
        self.popdown()
        self.ctl.switch_profile(saved.id)
