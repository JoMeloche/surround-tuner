"""Play an external input (a TV on the optical in) through Surround Tuner."""

from __future__ import annotations

from gi.repository import Adw, GLib, Gtk

from ...engine import devices
from ...engine.pwconfig import INPUT_RATE, input_quantum
from ...model import LATENCY_MAX_MS, LATENCY_MIN_MS
from .base import Page

POLL_SECONDS = 1
# Below this the input counts as silent. Optical PCM silence is digital zero,
# so anything audible is far above it.
SIGNAL_DB = -70.0

STATUS = {
    "off": ("Off", "media-playback-stop-symbolic", ""),
    "no-device": ("Input not found. Is the sound card plugged in?", "dialog-warning-symbolic", "warning"),
    "no-engine": ("Starting the audio engine…", "content-loading-symbolic", ""),
    "idle": ("Connected, waiting for audio", "content-loading-symbolic", ""),
    "silent": ("Connected, but no sound is coming in", "dialog-warning-symbolic", "warning"),
    "signal": ("Playing", "object-select-symbolic", "success"),
}


class TvInputPage(Page):
    page_id = "input"
    page_title = "TV input"
    page_icon = "st-input-symbolic"

    def __init__(self, ctl) -> None:
        super().__init__(ctl)
        ext = lambda: self.profile.external_input  # noqa: E731
        self._names: list[str] = []
        self._poll = 0
        self._polling = False
        self._guess = None

        g = Adw.PreferencesGroup(
            title="Play your TV through your speakers",
            description="Connect the TV's optical output to your sound card's optical input. "
                        "Consoles and TV apps then get the same 7.1 upmix, bass redirection and "
                        "EQ as your PC.",
        )
        refresh = Gtk.Button(icon_name="view-refresh-symbolic", valign=Gtk.Align.CENTER,
                             tooltip_text="Look for inputs again")
        refresh.add_css_class("flat")
        refresh.connect("clicked", lambda _b: self._load_sources())
        g.set_header_suffix(refresh)

        self.enable = Adw.SwitchRow(title="Play the TV input", subtitle="Runs together with your PC's sound")
        self.enable.connect("notify::active", self._toggled)
        g.add(self.enable)

        self.source_model = Gtk.StringList()
        self.source_row = Adw.ComboRow(title="Input", subtitle="Digital and Sound Blaster inputs are listed first",
                                       model=self.source_model)
        self.source_row.connect("notify::selected", self._source_selected)
        g.add(self.source_row)

        self.status_row = Adw.ActionRow(title="Status", subtitle="Off")
        self.status_icon = Gtk.Image.new_from_icon_name("media-playback-stop-symbolic")
        self.status_row.add_prefix(self.status_icon)
        self.level = Gtk.LevelBar(min_value=0, max_value=1, valign=Gtk.Align.CENTER, width_request=120)
        self.level.add_css_class("input-level")
        self.status_row.add_suffix(self.level)
        g.add(self.status_row)
        self.add(g)

        # ---- sound -------------------------------------------------------
        s = Adw.PreferencesGroup(title="Sound")
        self.latency_row = self.spin(
            "Latency", "", LATENCY_MIN_MS, LATENCY_MAX_MS, 1, 0,
            lambda: ext().latency_ms, lambda v: setattr(ext(), "latency_ms", v),
        )
        self.latency_row.get_adjustment().connect("value-changed", lambda _a: self._latency_text())
        s.add(self.latency_row)
        self.upmix_row = self.switch(
            "Upmix to 7.1", "Spread the TV's stereo sound over all your speakers",
            lambda: ext().upmix, lambda v: setattr(ext(), "upmix", v),
        )
        s.add(self.upmix_row)
        self.add(s)

        # ---- setup help --------------------------------------------------
        h = Adw.PreferencesGroup(
            title="Setup",
            description="The Sound Blaster X4's optical input is the round “Line in / Optical in” "
                        "jack on the back. It takes stereo PCM only.",
        )
        for title, subtitle in (
            ("Use a mini-TOSLINK plug", "A TOSLINK to 3.5 mm mini-optical cable or adapter fits the X4's combo jack."),
            ("Set the TV's digital audio to PCM",
             "In the TV's sound settings, set Digital audio out to PCM (or Stereo). "
             "Dolby Digital and DTS can't be read by the X4's input and play as silence."),
            ("Turn off the TV's speakers", "Choose the optical output only, so you don't hear an echo."),
            ("Still silent?", "Run “alsamixer -c X4” in a terminal, press F4 and switch the input "
                              "to optical or S/PDIF if there is such a control."),
            ("Lip sync", "Turn on the TV's game mode. Lower the latency here until you hear crackles, "
                         "then raise it a little."),
        ):
            h.add(Adw.ActionRow(title=title, subtitle=subtitle, subtitle_lines=0))
        self.add(h)

        self._syncs.append(self._sync)
        self.connect("map", lambda _w: self._start_polling())
        self.connect("unmap", lambda _w: self._stop_polling())
        ctl.on_status(lambda _r: self._update_status())
        self._load_sources()
        self._sync()

    # ---- sources ---------------------------------------------------------

    def _load_sources(self) -> None:
        self.ctl.run_async(devices.list_sources, self._fill)

    def _fill(self, sources) -> None:
        if isinstance(sources, Exception):
            sources = []
        self._loading = True
        try:
            self._names = [s.name for s in sources]
            labels = [s.label for s in sources]
            cur = self.profile.external_input.device
            if cur and cur not in self._names:
                self._names.append(cur)
                labels.append(f"{cur} (not connected)")
            self.source_model.splice(0, self.source_model.get_n_items(), labels)
            self._guess = devices.guess_tv_input(sources)
        finally:
            self._loading = False
        self._sync()

    def _sync(self) -> None:
        was = self._loading
        self._loading = True
        try:
            ext = self.profile.external_input
            self.enable.set_active(ext.enabled)
            for row in (self.source_row, self.latency_row, self.upmix_row):
                row.set_sensitive(ext.enabled)
            if ext.device in self._names:
                self.source_row.set_selected(self._names.index(ext.device))
            self._latency_text()
        finally:
            self._loading = was

    def _latency_text(self) -> None:
        ms = self.latency_row.get_adjustment().get_value()
        frames = input_quantum(ms)
        self.latency_row.set_subtitle(
            f"ms. Runs as {frames} samples ≈ {frames / INPUT_RATE * 1000:.1f} ms per buffer. "
            "Lower is better for lip sync and games."
        )

    def _toggled(self, row, _p) -> None:
        if self._loading:
            return
        ext = self.profile.external_input
        if row.get_active():
            if not self._names:
                self.get_root().toast("No input device found")
                self._sync()
                return
            if not ext.device:
                i = self.source_row.get_selected()
                if self._guess is not None:
                    ext.device = self._guess.name
                else:
                    ext.device = self._names[i if 0 <= i < len(self._names) else 0]
            ext.enabled = True
        else:
            ext.enabled = False
        self._sync()
        self.ctl.changed()
        self._update_status()

    def _source_selected(self, row, _p) -> None:
        if self._loading:
            return
        i = row.get_selected()
        if 0 <= i < len(self._names):
            self.profile.external_input.device = self._names[i]
            self.ctl.changed()

    # ---- live status -----------------------------------------------------

    def _start_polling(self) -> None:
        if not self._poll:
            self._poll = GLib.timeout_add_seconds(POLL_SECONDS, self._tick)
        self._update_status()

    def _stop_polling(self) -> None:
        if self._poll:
            GLib.source_remove(self._poll)
            self._poll = 0

    def _tick(self) -> bool:
        self._update_status()
        return GLib.SOURCE_CONTINUE

    def _update_status(self) -> None:
        if self._polling:
            return
        self._polling = True
        profile = self.profile
        engine = self.ctl.engine

        def work():
            state = engine.input_status(profile)
            level = None
            if state in ("running", "idle"):
                level = engine.input_level_db(profile.external_input.device)
                if level is not None:
                    state = "signal" if level > SIGNAL_DB else "silent"
            return state, level

        def done(res) -> None:
            self._polling = False
            if isinstance(res, Exception):
                return
            self._show(*res)

        self.ctl.run_async(work, done)

    def _show(self, state: str, level: float | None) -> None:
        text, icon, css = STATUS.get(state, STATUS["off"])
        self.status_row.set_subtitle(text)
        self.status_icon.set_from_icon_name(icon)
        for c in ("success", "warning"):
            self.status_icon.remove_css_class(c)
        if css:
            self.status_icon.add_css_class(css)
        # Show -60..0 dBFS on the meter.
        self.level.set_value(0.0 if level is None else min(1.0, max(0.0, (level + 60) / 60)))
        self.level.set_visible(state not in ("off", "no-device"))
