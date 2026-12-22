"""Saved profiles: switch, make and edit them, and switch automatically."""

from __future__ import annotations

from gi.repository import Adw, Gtk

from ...profiles import (
    HOLD_MAX_S,
    HOLD_MIN_S,
    ICONS,
    MAX_PROFILES,
    TEMPLATES,
    TRIGGER_APP,
    TRIGGER_TV,
    TV,
    SavedProfile,
    Trigger,
    clean_name,
    extract_sound,
)
from ..profile_menu import profile_icon
from .base import Page


def trigger_text(saved: SavedProfile) -> str:
    return ", ".join(t.title for t in saved.triggers)


class IconPicker(Adw.PreferencesRow):
    """A row of icons to choose from."""

    def __init__(self, current: str, on_pick) -> None:
        super().__init__(title="Icon", activatable=False)
        box = Gtk.Box(homogeneous=True, margin_top=10, margin_bottom=10, margin_start=6, margin_end=6)
        group = None
        self.buttons: dict[str, Gtk.ToggleButton] = {}
        for key, label in ICONS:
            button = Gtk.ToggleButton(tooltip_text=label, halign=Gtk.Align.CENTER)
            button.set_child(Gtk.Image(icon_name=profile_icon(key), pixel_size=20))
            button.add_css_class("circular")
            button.add_css_class("icon-choice")
            button.update_property([Gtk.AccessibleProperty.LABEL], [label])
            if group:
                button.set_group(group)
            group = group or button
            button.set_active(key == current)
            button.connect("toggled", lambda b, k=key: b.get_active() and on_pick(k))
            self.buttons[key] = button
            box.append(button)
        self.set_child(box)

    def pick(self, key: str) -> None:
        self.buttons[key].set_active(True)


class SheetDialog(Adw.Dialog):
    """A dialog with a header bar, preference groups and room for toasts."""

    def __init__(self, title: str, height: int = 640) -> None:
        super().__init__(title=title, content_width=460, content_height=height)
        self.page = Adw.PreferencesPage()
        self.header = Adw.HeaderBar()
        view = Adw.ToolbarView()
        view.add_top_bar(self.header)
        view.set_content(self.page)
        self.set_child(view)


class NewProfileDialog(SheetDialog):
    def __init__(self, page: "ProfilesPage") -> None:
        super().__init__("New profile", 560)
        self.owner = page
        self.template = ""
        self.icon = "star"
        self.typed = False

        cancel = Gtk.Button(label="Cancel")
        cancel.connect("clicked", lambda _b: self.close())
        self.header.pack_start(cancel)
        self.create = Gtk.Button(label="Create")
        self.create.add_css_class("suggested-action")
        self.create.connect("clicked", self._create)
        self.header.pack_end(self.create)
        self.header.set_show_end_title_buttons(False)
        self.header.set_show_start_title_buttons(False)

        g = Adw.PreferencesGroup()
        self.name = Adw.EntryRow(title="Name")
        self.name.connect("changed", self._name_changed)
        self.name.connect("entry-activated", self._create)
        g.add(self.name)
        self.icons = IconPicker(self.icon, lambda k: setattr(self, "icon", k))
        g.add(self.icons)
        self.page.add(g)

        start = Adw.PreferencesGroup(title="Start from")
        group = None
        active = page.ctl.store.active.name
        choices = [("", "The sound you have now", f"A copy of “{active}”"),
                   ("movies", "Movies", "3D sound with height, and voices lifted to the screen"),
                   ("games", "Games", "3D sound tuned for hearing where things are"),
                   ("music", "Music", "No 3D sound, just your speakers and EQ")]
        for key, title, subtitle in choices:
            check = Gtk.CheckButton(valign=Gtk.Align.CENTER)
            if group:
                check.set_group(group)
            group = group or check
            check.set_active(key == "")
            check.connect("toggled", lambda c, k=key: c.get_active() and self._pick(k))
            row = Adw.ActionRow(title=title, subtitle=subtitle, activatable_widget=check)
            row.add_prefix(check)
            start.add(row)
        self.page.add(start)
        self.set_focus(self.name)
        self._name_changed()

    def _pick(self, key: str) -> None:
        self.template = key
        t = TEMPLATES.get(key)
        self.icons.pick(t["icon"] if t else "star")
        if not self.typed:
            self.name.set_text(self.owner.ctl.store.unique_name(t["name"]) if t else "")
            self.typed = False

    def _name_changed(self, *_a) -> None:
        self.typed = bool(self.name.get_text())
        self.create.set_sensitive(bool(clean_name(self.name.get_text())))

    def _create(self, *_a) -> None:
        name = clean_name(self.name.get_text())
        if not name:
            return
        ctl = self.owner.ctl
        saved = ctl.store.new_from(ctl.profile, self.template, name, self.icon)
        self.close()
        ctl.switch_profile(saved.id)
        self.owner.get_root().toast(f"Now using “{saved.name}”. Changes you make are saved in it.")


class EditProfileDialog(SheetDialog):
    def __init__(self, page: "ProfilesPage", saved: SavedProfile) -> None:
        super().__init__(saved.name)
        self.owner = page
        self.ctl = page.ctl
        self.saved = saved

        g = Adw.PreferencesGroup()
        self.name = Adw.EntryRow(title="Name", text=saved.name, show_apply_button=True)
        self.name.connect("apply", self._rename)
        g.add(self.name)
        g.add(IconPicker(saved.icon, self._set_icon))
        self.page.add(g)

        self.triggers = Adw.PreferencesGroup(
            title="Switch to it when",
            description="Starts when the app plays sound, not just when it is open.",
        )
        self.page.add(self.triggers)
        self._rows: list[Gtk.Widget] = []
        self._fill_triggers()

        more = Adw.PreferencesGroup()
        order = Adw.ActionRow(title="Position", subtitle="The order here, in the menu and on your phone")
        for icon, tip, step in (("go-up-symbolic", "Move earlier", -1), ("go-down-symbolic", "Move later", 1)):
            b = Gtk.Button(icon_name=icon, tooltip_text=tip, valign=Gtk.Align.CENTER)
            b.add_css_class("flat")
            b.connect("clicked", lambda _b, s=step: (self.ctl.store.move(saved.id, s), self.ctl.store_changed()))
            order.add_suffix(b)
        more.add(order)
        copy = Adw.ButtonRow(title="Duplicate") if hasattr(Adw, "ButtonRow") else None
        delete = Adw.ButtonRow(title="Delete") if hasattr(Adw, "ButtonRow") else None
        if copy is None:  # libadwaita older than 1.6
            copy = Page.button_row("Duplicate", "Make a copy to change", "Duplicate", self._duplicate)
            delete = Page.button_row("Delete", "", "Delete", self._delete, css="destructive-action")
        else:
            copy.connect("activated", lambda _r: self._duplicate())
            delete.connect("activated", lambda _r: self._delete())
            delete.add_css_class("destructive-action")
        more.add(copy)
        if len(self.ctl.store.profiles) > 1:
            more.add(delete)
        self.page.add(more)
        # Save a name that was typed but not applied.
        self.connect("closed", lambda _d: self._rename())

    # ---- name and icon -----------------------------------------------------------

    def _rename(self, *_a) -> None:
        name = clean_name(self.name.get_text())
        store = self.ctl.store
        if store.get(self.saved.id) is None or name == self.saved.name:
            return
        if name:
            self.saved.name = ""  # so it doesn't collide with itself
            self.saved.name = store.unique_name(name)
            self.ctl.store_changed()
            self.set_title(self.saved.name)
        self.name.set_text(self.saved.name)

    def _set_icon(self, key: str) -> None:
        self.saved.icon = key
        self.ctl.store_changed()

    # ---- triggers ----------------------------------------------------------------

    def _fill_triggers(self) -> None:
        for row in self._rows:
            self.triggers.remove(row)
        self._rows = []

        def add(row: Gtk.Widget) -> None:
            self.triggers.add(row)
            self._rows.append(row)

        ext = self.ctl.profile.external_input
        tv = Adw.SwitchRow(title="The TV input plays", active=TV in self.saved.triggers)
        shared = [p.name for p in self.ctl.store.profiles if p is not self.saved and TV in p.triggers]
        if not ext.enabled:
            tv.set_subtitle("Turn on the TV input on its page first")
        elif shared:
            tv.set_subtitle(f"Shared with {', '.join(shared)}. The one you used last is picked")
        else:
            tv.set_subtitle("Your PS5, Switch 2 or anything else on the TV. The app can't tell which one it is")
        tv.set_subtitle_lines(0)
        tv.add_prefix(Gtk.Image.new_from_icon_name(profile_icon("tv")))
        tv.connect("notify::active", lambda r, _p: self._toggle_tv(r.get_active()))
        add(tv)

        for trigger in self.saved.triggers:
            if trigger.kind != TRIGGER_APP:
                continue
            row = Adw.ActionRow(title=trigger.title, subtitle="Plays sound", use_markup=False)
            row.add_prefix(Gtk.Image.new_from_icon_name(profile_icon("sound")))
            b = Gtk.Button(icon_name="user-trash-symbolic", tooltip_text="Remove", valign=Gtk.Align.CENTER)
            b.add_css_class("flat")
            b.connect("clicked", lambda _b, t=trigger: self._remove(t))
            row.add_suffix(b)
            add(row)

        apps = Adw.ExpanderRow(title="Add an app", subtitle="Apps that played sound recently")
        apps.add_prefix(Gtk.Image.new_from_icon_name("list-add-symbolic"))
        have = {t.app for t in self.saved.triggers}
        playing = {a.app for a in self.owner.session.snapshot.apps}
        choices = [a for a in self.ctl.store.recent_apps if a[0] not in have]
        for app, label in sorted(choices, key=lambda a: a[0] not in playing):
            used_by = self.ctl.store.for_trigger(f"{TRIGGER_APP}:{app}")
            subtitle = "Playing now" if app in playing else ""
            if used_by:
                subtitle = f"Moves here from {used_by.name}"
            row = Adw.ActionRow(title=label, subtitle=subtitle, use_markup=False, activatable=True)
            row.add_suffix(Gtk.Image.new_from_icon_name("list-add-symbolic"))
            row.connect("activated", lambda _r, a=app, n=label: self._add_app(a, n))
            apps.add_row(row)
        hint = Adw.ActionRow(title="Don't see it?" if choices else "Nothing yet",
                             subtitle="Play something in the app, and it shows up here.")
        hint.add_css_class("dim-label")
        apps.add_row(hint)
        add(apps)

    def _changed_triggers(self) -> None:
        self.owner.enable_auto_if_first()
        self.ctl.store_changed()
        self._fill_triggers()

    def _toggle_tv(self, on: bool) -> None:
        self.saved.triggers = [t for t in self.saved.triggers if t.kind != TRIGGER_TV]
        if on:
            self.saved.triggers.insert(0, TV)
        self._changed_triggers()

    def _add_app(self, app: str, label: str) -> None:
        # An app starts one profile, so take it from any other.
        for p in self.ctl.store.profiles:
            p.triggers = [t for t in p.triggers if t.app != app or t.kind != TRIGGER_APP]
        self.saved.triggers.append(Trigger(TRIGGER_APP, app, label))
        self._changed_triggers()

    def _remove(self, trigger: Trigger) -> None:
        self.saved.triggers = [t for t in self.saved.triggers if t != trigger]
        self._changed_triggers()

    # ---- copy and delete ---------------------------------------------------------

    def _duplicate(self) -> None:
        store = self.ctl.store
        if len(store.profiles) >= MAX_PROFILES:
            return
        if self.saved.id == store.active_id:
            sound = extract_sound(self.ctl.profile.to_dict())
        else:
            sound = self.saved.sound
        new = store.add(self.saved.name, self.saved.icon, sound, self.saved.calibration)
        self.ctl.store_changed()
        self.close()
        self.owner.edit(new)

    def _delete(self) -> None:
        self.close()
        self.owner.delete(self.saved)


class ProfilesPage(Page):
    page_id = "profiles"
    page_title = "Profiles"
    page_icon = "st-profiles-symbolic"

    def __init__(self, ctl, session, background) -> None:
        super().__init__(ctl)
        self.session = session
        self.background = background

        top = Adw.PreferencesGroup(
            title="Profiles",
            description="A sound for each thing you do. What you change on the other pages is saved "
                        "in the profile you're using.",
        )
        self.cards = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, homogeneous=True,
                                 min_children_per_line=2, max_children_per_line=4,
                                 column_spacing=12, row_spacing=12)
        top.add(self.cards)
        self.add(top)

        auto = Adw.PreferencesGroup(title="Automatic switching")
        a = lambda: self.ctl.store.auto  # noqa: E731
        self.auto_row = Adw.SwitchRow(title="Switch automatically")
        self.auto_row.set_subtitle_lines(0)
        self.auto_row.connect("notify::active", lambda r, _p: self._set_auto("enabled", r.get_active()))
        auto.add(self.auto_row)
        self.back_row = Adw.SwitchRow(title="Go back afterwards",
                                      subtitle="Return to the profile you were using when it stops")
        self.back_row.connect("notify::active", lambda r, _p: self._set_auto("go_back", r.get_active()))
        auto.add(self.back_row)
        adj = Gtk.Adjustment(lower=HOLD_MIN_S, upper=HOLD_MAX_S, step_increment=5, page_increment=30)
        self.hold_row = Adw.SpinRow(title="Wait before going back", adjustment=adj,
                                    subtitle="Seconds of silence, so a pause doesn't switch")
        adj.connect("value-changed", lambda x: self._set_auto("hold_s", x.get_value()))
        auto.add(self.hold_row)
        self.add(auto)

        info = Adw.PreferencesGroup(title="What a profile saves")
        for title, subtitle, icon in (
            ("Its own", "3D sound, equalizer, upmix, dialogue and other boosts, subwoofer and bass levels, "
                        "headphone sound", "st-profiles-symbolic"),
            ("Shared by all", "Speaker setup, room correction, Auto EQ, devices, TV input and night mode. "
                              "Measure your room once and every profile benefits", "st-speakers-symbolic"),
        ):
            row = Adw.ActionRow(title=title, subtitle=subtitle, subtitle_lines=0)
            row.add_prefix(Gtk.Image.new_from_icon_name(icon))
            info.add(row)
        self.add(info)

        self._auto = a
        self._shown: tuple | None = None
        ctl.on_store(self.sync)
        session.on_change(self.sync)
        background.on_change.append(self.sync)
        self.sync()

    # ---- showing -----------------------------------------------------------------

    def sync(self) -> None:
        store = self.ctl.store
        self._loading = True
        try:
            self.auto_row.set_active(store.auto.enabled)
            self.back_row.set_active(store.auto.go_back)
            self.hold_row.get_adjustment().set_value(store.auto.hold_s)
        finally:
            self._loading = False
        self.back_row.set_sensitive(store.auto.enabled)
        self.hold_row.set_sensitive(store.auto.enabled and store.auto.go_back)
        self.auto_row.set_subtitle(self._auto_text())
        shown = (store.active_id, [(p.id, p.name, p.icon, trigger_text(p)) for p in store.profiles])
        if shown != self._shown:
            self._shown = shown
            self.cards.remove_all()
            for saved in store.profiles:
                self.cards.append(self._card(saved))
            if len(store.profiles) < MAX_PROFILES:
                self.cards.append(self._new_card())

    def _auto_text(self) -> str:
        store = self.ctl.store
        if not store.trigger_keys():
            return "Edit a profile to choose the app or TV input that starts it"
        if not store.auto.enabled:
            return "Off. Profiles only change when you pick one"
        if not self.background.available:
            return "Works while this window is open"
        return "Keeps working when this window is closed"

    def _card(self, saved: SavedProfile) -> Gtk.Widget:
        active = saved.id == self.ctl.store.active_id
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        icon = Gtk.Image(icon_name=profile_icon(saved.icon), pixel_size=24, halign=Gtk.Align.START)
        icon.add_css_class("profile-tile")
        icon.set_margin_bottom(8)
        name = Gtk.Label(label=saved.name, xalign=0, ellipsize=3)
        name.add_css_class("heading")
        text = "In use" if active else (trigger_text(saved) or "Switch by hand")
        if active and saved.triggers:
            text = f"In use · {trigger_text(saved)}"
        sub = Gtk.Label(label=text, xalign=0, ellipsize=3)
        sub.add_css_class("caption")
        sub.add_css_class("profile-sub")
        for w in (icon, name, sub):
            box.append(w)
        button = Gtk.Button(child=box, tooltip_text=text)
        button.add_css_class("card")
        button.add_css_class("profile-card")
        if active:
            button.add_css_class("active")
        button.update_property([Gtk.AccessibleProperty.LABEL],
                               [f"{saved.name}, in use" if active else f"Switch to {saved.name}"])
        button.connect("clicked", lambda _b: self.ctl.switch_profile(saved.id))
        edit = Gtk.Button(icon_name="document-edit-symbolic", tooltip_text=f"Edit {saved.name}",
                          halign=Gtk.Align.END, valign=Gtk.Align.START, margin_top=8, margin_end=8)
        edit.add_css_class("flat")
        edit.add_css_class("circular")
        edit.connect("clicked", lambda _b: self.edit(saved))
        overlay = Gtk.Overlay(child=button)
        overlay.add_overlay(edit)
        return self._child(overlay)

    def _new_card(self) -> Gtk.Widget:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, valign=Gtk.Align.CENTER)
        box.append(Gtk.Image(icon_name="list-add-symbolic", pixel_size=24))
        box.append(Gtk.Label(label="New profile"))
        button = Gtk.Button(child=box)
        button.add_css_class("profile-card")
        button.add_css_class("new")
        button.connect("clicked", lambda _b: NewProfileDialog(self).present(self))
        return self._child(button)

    @staticmethod
    def _child(widget: Gtk.Widget) -> Gtk.FlowBoxChild:
        # The button inside takes the focus, not the cell around it.
        return Gtk.FlowBoxChild(child=widget, focusable=False)

    # ---- actions -----------------------------------------------------------------

    def _set_auto(self, name: str, value: object) -> None:
        if self._loading:
            return
        setattr(self._auto(), name, value)
        self.ctl.store_changed()

    def enable_auto_if_first(self) -> None:
        """Choosing the first app or TV input means wanting it to switch."""
        store = self.ctl.store
        if not store.auto.enabled and sum(len(p.triggers) for p in store.profiles) == 1:
            store.auto.enabled = True

    def edit(self, saved: SavedProfile) -> None:
        EditProfileDialog(self, saved).present(self)

    def delete(self, saved: SavedProfile) -> None:
        store = self.ctl.store
        was_active = saved.id == store.active_id
        if was_active:
            i = store.profiles.index(saved)
            self.ctl.switch_profile(store.profiles[i - 1 if i else 1].id)
        removed, index = store.remove(saved.id)
        self.ctl.store_changed()

        def undo() -> None:
            store.restore(removed, index)
            self.ctl.store_changed()
            if was_active:
                self.ctl.switch_profile(removed.id)

        self.get_root().toast(f"“{removed.name}” deleted", "Undo", undo)
