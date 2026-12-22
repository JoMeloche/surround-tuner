from __future__ import annotations

from gi.repository import Adw, Gtk

from ...engine.graph import suggested_preamp_db
from ...engine.meters import IN, OUT
from ...engine.service import ApplyResult
from ...model import MODE_HEADPHONES, MODE_SPEAKERS
from ..widgets.level_feed import LevelFeed
from ..widgets.meter_bars import MeterBars
from ..widgets.mode_toggles import ModeToggles
from .base import Page


class OverviewPage(Page):
    page_id = "overview"
    page_title = "Overview"
    page_icon = "st-home-symbolic"

    def __init__(self, ctl) -> None:
        super().__init__(ctl)

        # ---- hero card ---------------------------------------------------
        hero = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=18)
        hero.add_css_class("hero")
        icon = Gtk.Image.new_from_icon_name("st-surround-symbolic")
        icon.set_pixel_size(56)
        icon.add_css_class("hero-icon")
        hero.append(icon)
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4, hexpand=True,
                       valign=Gtk.Align.CENTER)
        title = Gtk.Label(label="Surround Tuner", xalign=0)
        title.add_css_class("hero-title")
        self.status_label = Gtk.Label(label="Starting…", xalign=0, wrap=True)
        self.status_label.add_css_class("hero-status")
        text.append(title)
        text.append(self.status_label)
        hero.append(text)
        self.power = Gtk.Switch(valign=Gtk.Align.CENTER)
        self.power.add_css_class("hero-switch")
        self.power.set_tooltip_text("Turn processing on or off")
        self.power.connect("notify::active", lambda s, _p: self._commit(self._set_enabled, s.get_active()))
        self._syncs.append(lambda: self.power.set_active(self.profile.enabled))
        hero.append(self.power)
        hero_group = Adw.PreferencesGroup()
        hero_group.add(hero)
        self.add(hero_group)

        # ---- live levels -------------------------------------------------
        live = Adw.PreferencesGroup(title="Live levels")
        more = Gtk.Button(label="Details", valign=Gtk.Align.CENTER, tooltip_text="Open the Levels page")
        more.add_css_class("flat")
        more.connect("clicked", lambda _b: self.get_root().show_page("levels"))
        live.set_header_suffix(more)
        self.bars = MeterBars(height=130, compact=True)
        live.add(self.bars)
        self.add(live)
        self.feed = LevelFeed(ctl, self.bars, (OUT, IN), self._level_frame)

        # ---- sound modes ----------------------------------------------------
        modes = Adw.PreferencesGroup(title="Sound modes")
        more = Gtk.Button(label="Adjust", valign=Gtk.Align.CENTER)
        more.add_css_class("flat")
        more.connect("clicked", lambda _b: self.get_root().show_page("modes"))
        modes.set_header_suffix(more)
        self.mode_toggles = ModeToggles(ctl)
        self._syncs.append(self.mode_toggles.sync)
        modes.add(self.mode_toggles)
        self.add(modes)

        # ---- output ------------------------------------------------------
        out = Adw.PreferencesGroup(
            title="Output",
            description="Surround Tuner creates a virtual 7.1 device called “Surround Tuner”. "
                        "Apps play into it, and the processed sound goes to your sound card.",
        )
        refresh = Gtk.Button(icon_name="view-refresh-symbolic", valign=Gtk.Align.CENTER,
                             tooltip_text="Look for devices again")
        refresh.add_css_class("flat")
        refresh.connect("clicked", lambda _b: self.ctl.refresh_sinks())
        out.set_header_suffix(refresh)

        self.device_model = Gtk.StringList()
        self.device_row = Adw.ComboRow(title="Sound card", subtitle="Where the speakers are connected",
                                       model=self.device_model)
        self.device_row.connect("notify::selected", self._device_selected)
        self._device_names: list[str] = []
        out.add(self.device_row)

        out.add(self.combo(
            "Listening with", "Headphones get a virtual 7.1 mix",
            [(MODE_SPEAKERS, "7.1 speakers"), (MODE_HEADPHONES, "Headphones (virtual 7.1)")],
            lambda: self.profile.mode, lambda v: setattr(self.profile, "mode", v),
        ))
        out.add(self.switch(
            "Upmix stereo to 7.1", "Music, games and videos in stereo play on all your speakers",
            lambda: self.profile.upmix.enabled, lambda v: setattr(self.profile.upmix, "enabled", v),
        ))
        out.add(self.button_row(
            "Use for all apps", "Make Surround Tuner the default output device",
            "Make default", self._make_default, css="suggested-action",
        ))
        self.add(out)

        # ---- headroom ----------------------------------------------------
        level = Adw.PreferencesGroup(
            title="Headroom",
            description="EQ boosts can clip. A negative preamp keeps them clean.",
        )
        level.add(self.spin("Preamp", "Applied to every channel, in dB", -30, 6, 0.5, 1,
                            lambda: self.profile.preamp_db,
                            lambda v: setattr(self.profile, "preamp_db", v)))
        level.add(self.button_row("Automatic headroom", "Set the preamp from your current EQ and levels",
                                  "Set", self._auto_headroom))
        self.add(level)

        ctl.on_sinks(self._fill_devices)
        ctl.on_status(self._status)
        self.refresh()

    def _level_frame(self, moved: bool, _dt: float) -> None:
        if moved:
            phones = self.profile.mode == MODE_HEADPHONES
            # On headphones show the virtual speakers, not the two ears.
            self.bars.levels = self.feed[IN if phones else OUT]
            self.bars.off = {c for c, s in self.profile.speakers.items() if not s.enabled}
            self.bars.queue_draw()

    # ---- callbacks ---------------------------------------------------------

    def _set_enabled(self, on: bool) -> None:
        self.profile.enabled = on

    def _fill_devices(self) -> None:
        self._loading = True
        try:
            self._device_names = [s.name for s in self.ctl.sinks]
            labels = [s.label for s in self.ctl.sinks]
            current = self.profile.output_device
            if current and current not in self._device_names:
                self._device_names.append(current)
                labels.append(f"{current} (not connected)")
            self.device_model.splice(0, self.device_model.get_n_items(), labels)
            if current in self._device_names:
                self.device_row.set_selected(self._device_names.index(current))
        finally:
            self._loading = False

    def _device_selected(self, row, _p) -> None:
        i = row.get_selected()
        if 0 <= i < len(self._device_names):
            self._commit(lambda v: setattr(self.profile, "output_device", v), self._device_names[i])

    def _make_default(self) -> None:
        def done(ok) -> None:
            self.get_root().toast("Surround Tuner is now the default output" if ok is True
                                  else "Could not change the default output")
        self.ctl.run_async(self.ctl.engine.make_default, done)

    def _auto_headroom(self) -> None:
        self.profile.preamp_db = suggested_preamp_db(self.profile)
        self.refresh()
        self.ctl.changed()

    def _status(self, result: ApplyResult) -> None:
        text = {
            "live": "Running. Changes apply instantly.",
            "restarted": "Running. Changes apply instantly.",
            "stopped": "Off. Your audio plays without processing.",
        }.get(result.action, result.message or "Something went wrong")
        if result.action == "error":
            text = f"Not running: {result.message}"
        self.status_label.set_label(text)
