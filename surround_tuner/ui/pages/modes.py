"""Night mode, dialogue boost, volume leveling and footstep boost."""

from __future__ import annotations

from typing import Callable

from gi.repository import Adw, Gtk

from ..widgets.loudness_view import LoudnessView
from .base import Page

TARGETS = [(-27.0, "Quiet, more dynamics"), (-22.0, "Normal"), (-17.0, "Loud, like streaming music")]


class ModesPage(Page):
    page_id = "modes"
    page_title = "Sound modes"
    page_icon = "st-modes-symbolic"

    def __init__(self, ctl) -> None:
        super().__init__(ctl)
        night = lambda: self.profile.night
        dialogue = lambda: self.profile.dialogue
        leveling = lambda: self.profile.leveling
        steps = lambda: self.profile.footsteps

        self.notice = Adw.PreferencesGroup(visible=False)
        warning = Adw.ActionRow(
            title="Sound modes are not available",
            subtitle="PipeWire on this system could not load them. Everything else keeps working.",
        )
        warning.add_prefix(Gtk.Image.new_from_icon_name("dialog-warning-symbolic"))
        self.notice.add(warning)
        self.add(self.notice)

        top = Adw.PreferencesGroup(
            description="How loud typical sounds are before and after night mode, dialogue boost and "
                        "footstep boost. Changes apply instantly.",
        )
        self.view = LoudnessView(lambda: self.profile)
        top.add(self.view)
        self.add(top)

        self.groups = []
        self._mode("Night mode", "Quieter explosions, clearer quiet moments", "st-night-symbolic", night, [
            self.slider("Strength", "How much loud and quiet sounds are evened out",
                        lambda: night().strength, lambda v: setattr(night(), "strength", v)),
            self.spin("Bass reduction", "dB. Low rumble travels through walls the most", 0, 18, 1, 0,
                      lambda: night().bass_cut_db, lambda v: setattr(night(), "bass_cut_db", v)),
        ])
        self._mode("Dialogue boost", "Voices come forward, the rest steps back while someone speaks",
                   "st-dialogue-symbolic", dialogue, [
                       self.slider("Amount", "Also makes voices a little brighter",
                                   lambda: dialogue().amount, lambda v: setattr(dialogue(), "amount", v)),
                   ])
        self._mode("Volume leveling", "TV, games and music play at a similar loudness",
                   "st-leveling-symbolic", leveling, [
                       self.combo("Loudness", "What everything is brought to", TARGETS,
                                  lambda: leveling().target_lufs,
                                  lambda v: setattr(leveling(), "target_lufs", v)),
                       self.spin("Most it may turn up", "dB. Lower keeps quiet films quieter", 0, 18, 1, 0,
                                 lambda: leveling().max_boost_db,
                                 lambda v: setattr(leveling(), "max_boost_db", v)),
                   ])
        self._mode("Footstep boost", "Hear footsteps and reloads in games, with less rumble over them",
                   "st-footsteps-symbolic", steps, [
                       self.slider("Amount", "High settings also bring up background noise",
                                   lambda: steps().amount, lambda v: setattr(steps(), "amount", v)),
                   ])

        # The modes can also be switched on the Overview page.
        self.connect("map", lambda *_a: self.refresh())
        ctl.on_status(self._status)
        self.refresh()

    def _mode(self, title: str, subtitle: str, icon: str, get: Callable[[], object], rows: list) -> None:
        """One mode: a row with its switch that unfolds to its settings."""
        row = Adw.ExpanderRow(title=title, subtitle=subtitle, show_enable_switch=True)
        row.add_prefix(Gtk.Image.new_from_icon_name(icon))
        for r in rows:
            row.add_row(r)

        def toggled(r, _p) -> None:
            self._commit(lambda v: setattr(get(), "enabled", v), r.get_enable_expansion())

        row.connect("notify::enable-expansion", toggled)

        def sync() -> None:
            on = bool(get().enabled)
            if row.get_enable_expansion() != on:
                row.set_enable_expansion(on)
                row.set_expanded(on)

        self._syncs.append(sync)
        # ExpanderRow starts enabled; settle it without saving anything.
        self._loading = True
        row.set_enable_expansion(bool(get().enabled))
        row.set_expanded(bool(get().enabled))
        self._loading = False
        group = Adw.PreferencesGroup()
        group.add(row)
        self.groups.append(group)
        self.add(group)

    def _status(self, _result) -> None:
        ok = self.ctl.engine.modes_available
        self.notice.set_visible(not ok)
        for group in self.groups:
            group.set_sensitive(ok)

    def after_change(self) -> None:
        if hasattr(self, "view"):
            self.view.queue_draw()
