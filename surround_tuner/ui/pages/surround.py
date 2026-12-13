from __future__ import annotations

import shutil
from pathlib import Path

from gi.repository import Adw, Gio, Gtk

from ... import paths
from .base import Page


class SurroundPage(Page):
    page_id = "surround"
    page_title = "Surround"
    page_icon = "st-surround-symbolic"

    def __init__(self, ctl) -> None:
        super().__init__(ctl)
        u = lambda: self.profile.upmix  # noqa: E731
        hp = lambda: self.profile.headphones  # noqa: E731

        up = Adw.PreferencesGroup(
            title="Stereo to 7.1 upmix",
            description="Spreads stereo music and games over all your speakers: dialogue to the "
                        "centre, ambience to the sides and rears. Real 5.1 and 7.1 sound is left as is.",
        )
        up.add(self.switch("Upmix stereo", "Apps already playing may need to be restarted",
                           lambda: u().enabled, lambda v: setattr(u(), "enabled", v)))
        up.add(self.combo("Method", "Smart steers ambience to the rears, Simple copies to all",
                          [("psd", "Smart"), ("simple", "Simple")],
                          lambda: u().method, lambda v: setattr(u(), "method", v)))
        up.add(self.switch("Fill the centre speaker", "Sends what both sides share, mostly voices, to the centre",
                           lambda: u().fc_cutoff_hz > 0,
                           lambda v: setattr(u(), "fc_cutoff_hz", 12000.0 if v else 0.0)))
        up.add(self.spin("Rear delay", "ms. Makes the rears feel further away", 0, 30, 1, 0,
                         lambda: u().rear_delay_ms, lambda v: setattr(u(), "rear_delay_ms", v)))
        up.add(self.spin("Stereo widening", "0 is off, 1 is the widest", 0, 1, 0.05, 2,
                         lambda: u().stereo_widen, lambda v: setattr(u(), "stereo_widen", v)))
        self.add(up)

        phones = Adw.PreferencesGroup(
            title="Headphone virtual surround",
            description="Used when “Listening with” is set to headphones. Each of the 7.1 channels "
                        "is placed around your head with head-related impulse responses (HRIR).",
        )
        self.hrir_row = Adw.ActionRow(title="HRIR", subtitle="")
        pick = Gtk.Button(label="Choose file…", valign=Gtk.Align.CENTER)
        pick.connect("clicked", lambda _b: self._choose_hrir())
        builtin = Gtk.Button(label="Built-in", valign=Gtk.Align.CENTER)
        builtin.add_css_class("flat")
        builtin.connect("clicked", lambda _b: self._set_hrir("builtin"))
        self.hrir_row.add_suffix(builtin)
        self.hrir_row.add_suffix(pick)
        self._syncs.append(self._sync_hrir)
        phones.add(self.hrir_row)
        phones.add(self.spin("Room", "Amount of simulated room (built-in HRIR)", 0, 1, 0.05, 2,
                             lambda: hp().room, lambda v: setattr(hp(), "room", v)))
        phones.add(self.spin("Subwoofer level", "dB", -20, 6, 0.5, 1,
                             lambda: hp().lfe_gain_db, lambda v: setattr(hp(), "lfe_gain_db", v)))
        self.add(phones)

        height = Adw.PreferencesGroup(title="3D height (Atmos-style)")
        row = Adw.ActionRow(
            title="Coming later",
            subtitle="Dolby Atmos decoding is proprietary and not available on Linux. The plan is "
                     "open height virtualisation for your 7.1 speakers instead.",
        )
        row.add_prefix(Gtk.Image.new_from_icon_name("st-surround-symbolic"))
        height.add(row)
        self.add(height)
        self._sync_hrir()

    def _sync_hrir(self) -> None:
        value = self.profile.headphones.hrir
        self.hrir_row.set_subtitle(
            "Built-in (spherical head model)" if value == "builtin" else Gio.File.new_for_path(value).get_basename()
        )

    def _set_hrir(self, value: str) -> None:
        self.profile.headphones.hrir = value
        self._sync_hrir()
        self.ctl.changed()

    def _choose_hrir(self) -> None:
        dialog = Gtk.FileDialog(title="Choose a HeSuVi HRIR (14-channel WAV)")
        filt = Gtk.FileFilter(name="WAV files")
        filt.add_pattern("*.wav")
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(filt)
        dialog.set_filters(filters)

        def done(dlg, res) -> None:
            try:
                f = dlg.open_finish(res)
            except Exception:
                return
            if f and f.get_path():
                # Copy it next to our config: the engine runs on the host and
                # can't read files the Flatpak sandbox got through a portal.
                src = Path(f.get_path())
                dest = paths.hrir_dir() / src.name
                try:
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    if src.resolve() != dest.resolve():
                        shutil.copyfile(src, dest)
                except OSError as exc:
                    self.get_root().toast(f"Could not use that file: {exc.strerror}")
                    return
                self._set_hrir(str(dest))

        dialog.open(self.get_root(), None, done)
