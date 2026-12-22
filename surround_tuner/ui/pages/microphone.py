"""Clean up the microphone for voice chat."""

from __future__ import annotations

import time

from gi.repository import Adw, GLib, Gtk

from ...dsp.voice import noise_floor_db
from ...dsp.wavio import read_wav
from ...engine import host, measure
from ...engine.micconfig import MIC_DESCRIPTION
from ..widgets import theme
from ..widgets.wave_view import WaveView
from .base import Page

POLL_SECONDS = 2
TEST_SECONDS = 6

STATUS = {
    "off": ("Off", "media-playback-stop-symbolic", ""),
    "starting": ("Starting…", "content-loading-symbolic", ""),
    "no-device": ("Microphone not found. It works again as soon as you plug it in",
                  "dialog-warning-symbolic", "warning"),
    "no-engine": ("Not running. Turn it off and on again", "dialog-warning-symbolic", "warning"),
    "ready": ("Ready. Your microphone stays off until an app records", "object-select-symbolic", "success"),
    "in-use": ("In use", "object-select-symbolic", "success"),
}


def guess_microphone(sources: list, default: str | None) -> str | None:
    """The system's current microphone, else a USB one or headset, else the
    first that isn't a digital input such as the TV's."""
    names = [s.name for s in sources]
    if default in names:
        return default
    for words in (("mic", "headset", "webcam"), ("usb",)):
        for s in sources:
            if any(w in f"{s.name} {s.description}".lower() for w in words):
                return s.name
    for s in sources:
        if not any(w in s.name.lower() for w in ("iec958", "spdif")):
            return s.name
    return None


class MicrophonePage(Page):
    page_id = "microphone"
    page_title = "Microphone"
    page_icon = "st-mic-symbolic"

    def __init__(self, ctl) -> None:
        super().__init__(ctl)
        m = lambda: self.profile.mic  # noqa: E731
        self._names: list[str] = []
        self._guess: str | None = None
        self._poll = 0
        self._polling = False
        self._player = None
        self._play_timer = 0
        self._test_timer = 0
        self._durations: dict[str, float] = {}
        self._files: dict[str, object] = {}

        # ---- on/off ------------------------------------------------------
        g = Adw.PreferencesGroup(
            title="Clean up your microphone",
            description="Removes background noise and the sound of your speakers, so people in voice "
                        "chat only hear you. Everything runs on this PC.",
        )
        refresh = Gtk.Button(icon_name="view-refresh-symbolic", valign=Gtk.Align.CENTER,
                             tooltip_text="Look for microphones again")
        refresh.add_css_class("flat")
        refresh.connect("clicked", lambda _b: self._load_sources())
        g.set_header_suffix(refresh)
        self.enable = Adw.SwitchRow(title="Microphone cleanup")
        self.enable.connect("notify::active", self._toggled)
        g.add(self.enable)
        self.source_model = Gtk.StringList()
        self.source_row = Adw.ComboRow(title="Microphone", model=self.source_model)
        self.source_row.connect("notify::selected", self._source_selected)
        g.add(self.source_row)
        self.default_row = self.switch(
            "Use for all apps", f"Makes “{MIC_DESCRIPTION}” the default. Otherwise pick it in each app",
            lambda: m().use_for_all_apps, lambda v: setattr(m(), "use_for_all_apps", v))
        g.add(self.default_row)
        self.status_row = Adw.ActionRow(title="Status")
        self.status_icon = Gtk.Image()
        self.status_row.add_prefix(self.status_icon)
        g.add(self.status_row)
        self.add(g)

        # ---- what to remove ----------------------------------------------
        self.remove_group = Adw.PreferencesGroup(title="Remove")
        self.remove_group.add(self.switch(
            "Background noise", "Fans, keyboard, traffic and hum",
            lambda: m().noise, lambda v: setattr(m(), "noise", v)))
        self.strength_row = self.slider(
            "Strength", "Lower sounds more natural, higher is quieter",
            lambda: m().noise_strength, lambda v: setattr(m(), "noise_strength", v))
        self.remove_group.add(self.strength_row)
        self.echo_row = self.switch(
            "Speaker sound", "",
            lambda: m().echo, lambda v: setattr(m(), "echo", v))
        self.remove_group.add(self.echo_row)
        self.remove_group.add(self.switch(
            "Rumble", "Desk bumps and handling noise below your voice",
            lambda: m().low_cut, lambda v: setattr(m(), "low_cut", v)))
        self.add(self.remove_group)

        # ---- voice -------------------------------------------------------
        self.voice_group = Adw.PreferencesGroup(title="Your voice")
        self.voice_group.add(self.switch(
            "Even out loudness", "Keeps your voice at the same level when you lean back or speak softly",
            lambda: m().auto_level, lambda v: setattr(m(), "auto_level", v)))
        self.voice_group.add(self.spin(
            "Volume", "dB. It can't distort: peaks are held back", -24, 24, 1, 0,
            lambda: m().gain_db, lambda v: setattr(m(), "gain_db", v)))
        self.voice_group.add(self.switch(
            "Mute while you're not talking", "Opens by itself when it hears speech",
            lambda: m().gate, lambda v: setattr(m(), "gate", v)))
        self.gate_row = self.slider(
            "How sure it must be", "Lower it if your words get cut off",
            lambda: m().gate_threshold, lambda v: setattr(m(), "gate_threshold", v))
        self.voice_group.add(self.gate_row)
        self.add(self.voice_group)

        # ---- test --------------------------------------------------------
        self.test_group = Adw.PreferencesGroup(
            title="Hear the difference",
            description="Records a few seconds with and without cleanup. For a good test, play some "
                        "music and talk. The recording stays on this PC and is deleted when you "
                        "leave this page.",
        )
        self.test_row = Adw.ActionRow(title="Record a test")
        self.test_btn = Gtk.Button(label="Record", valign=Gtk.Align.CENTER)
        self.test_btn.add_css_class("suggested-action")
        self.test_btn.connect("clicked", lambda _b: self._record())
        self.test_row.add_suffix(self.test_btn)
        self.test_group.add(self.test_row)
        self.waves: dict[str, tuple[Adw.PreferencesRow, WaveView, Gtk.Button, Gtk.Label]] = {}
        for key, title, colour in (("before", "Without cleanup", theme.WARM),
                                   ("after", "With cleanup", theme.ACCENT)):
            self.test_group.add(self._wave_row(key, title, colour))
        self.add(self.test_group)

        note = Adw.PreferencesGroup()
        tip = Adw.ActionRow(
            title="Room correction isn't affected",
            subtitle="It always measures with the real microphone, without any cleanup.",
        )
        tip.add_prefix(Gtk.Image.new_from_icon_name("dialog-information-symbolic"))
        note.add(tip)
        self.add(note)

        self._syncs.append(self._sync)
        self.connect("map", lambda _w: self._shown())
        self.connect("unmap", lambda _w: self._hidden())
        ctl.on_mic_status(self._applied)
        self._show_status("off")
        self._load_sources()
        self.refresh()

    def _wave_row(self, key: str, title: str, colour) -> Adw.PreferencesRow:
        row = Adw.PreferencesRow(activatable=False, visible=False)
        box = Gtk.Box(spacing=12, margin_top=10, margin_bottom=10, margin_start=12, margin_end=12)
        play = Gtk.Button(icon_name="media-playback-start-symbolic", valign=Gtk.Align.CENTER)
        play.add_css_class("circular")
        play.connect("clicked", lambda _b: self._toggle_play(key))
        box.append(play)
        column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        head = Gtk.Box(spacing=12)
        head.append(Gtk.Label(label=title, xalign=0, hexpand=True))
        info = Gtk.Label(xalign=1)
        info.add_css_class("dim-label")
        info.add_css_class("caption")
        info.add_css_class("numeric")
        head.append(info)
        column.append(head)
        wave = WaveView(colour)
        column.append(wave)
        box.append(column)
        row.set_child(box)
        self.waves[key] = (row, wave, play, info)
        self._set_play_icon(key, False)
        return row

    # ---- microphones -----------------------------------------------------

    def _load_sources(self) -> None:
        def work():
            return measure.list_sources(), self.ctl.mic.default_source()

        self.ctl.run_async(work, self._fill)

    def _fill(self, res) -> None:
        sources, default = ([], None) if isinstance(res, Exception) else res
        self._guess = guess_microphone(sources, default)
        self._names = [s.name for s in sources]
        labels = [s.description for s in sources]
        current = self.profile.mic.device
        if current and current not in self._names:
            self._names.append(current)
            labels.append(f"{current} (not connected)")
        was, self._loading = self._loading, True
        try:
            self.source_model.splice(0, self.source_model.get_n_items(), labels or ["No microphone found"])
        finally:
            self._loading = was
        self._sync()

    def _source_selected(self, row, _p) -> None:
        i = row.get_selected()
        if self._loading or not 0 <= i < len(self._names):
            return
        self.profile.mic.device = self._names[i]
        self.ctl.changed()
        if self.profile.mic.enabled:
            self._show_status("starting")

    def _toggled(self, row, _p) -> None:
        if self._loading:
            return
        mic = self.profile.mic
        on = row.get_active()
        if on and not mic.device:
            if not self._guess:
                self.get_root().toast("Connect a microphone first")
                self._sync()
                return
            mic.device = self._guess
        mic.enabled = on
        self._sync()
        self._show_status("starting" if on else "off")
        self.ctl.changed()

    # ---- keeping rows up to date -----------------------------------------

    def _sync(self) -> None:
        was, self._loading = self._loading, True
        try:
            mic = self.profile.mic
            self.enable.set_active(mic.enabled)
            shown = mic.device or self._guess
            if shown in self._names:
                self.source_row.set_selected(self._names.index(shown))
        finally:
            self._loading = was
        self.after_change()

    def after_change(self) -> None:
        if not hasattr(self, "test_group"):  # still building the page
            return
        mic = self.profile.mic
        self.source_row.set_sensitive(bool(self._names))
        for w in (self.default_row, self.remove_group, self.voice_group):
            w.set_sensitive(mic.enabled)
        self.strength_row.set_sensitive(mic.noise)
        self.gate_row.set_sensitive(mic.gate)
        if self.ctl.mic.echo_available:
            self.echo_row.set_subtitle("Games, films and other people's voices coming out of your speakers")
        else:
            self.echo_row.set_subtitle("Not available: this system's PipeWire was built without echo removal")
        self.echo_row.set_sensitive(self.ctl.mic.echo_available)
        if not self._test_timer:
            self.test_btn.set_sensitive(mic.enabled)
            self.test_row.set_subtitle("" if mic.enabled else "Turn on microphone cleanup first")

    # ---- status ----------------------------------------------------------

    def _applied(self, result) -> None:
        self.after_change()
        if result.action == "error":
            self._show_status("no-engine", result.message)
        elif self.get_mapped():
            self._update_status()

    def _shown(self) -> None:
        if not self._poll:
            self._poll = GLib.timeout_add_seconds(POLL_SECONDS, self._tick)
        self._load_sources()
        self._update_status()

    def _hidden(self) -> None:
        if self._poll:
            GLib.source_remove(self._poll)
            self._poll = 0
        self._stop_playing()
        if not self._test_timer:
            self._forget_test()

    def _tick(self) -> bool:
        self._update_status()
        return GLib.SOURCE_CONTINUE

    def _update_status(self) -> None:
        if self._polling:
            return
        self._polling = True
        profile = self.profile

        def done(res) -> None:
            self._polling = False
            if isinstance(res, Exception):
                return
            last = self.ctl.last_mic_result
            if res.state == "no-engine" and last is not None and last.action == "error":
                self._show_status("no-engine", last.message)
            elif res.state == "in-use":
                self._show_status("in-use", "In use by " + ", ".join(res.apps))
            else:
                self._show_status(res.state)

        self.ctl.run_async(lambda: self.ctl.mic.status(profile), done)

    def _show_status(self, state: str, text: str = "") -> None:
        default_text, icon, css = STATUS.get(state, STATUS["off"])
        self.status_row.set_subtitle(GLib.markup_escape_text(text or default_text))
        self.status_icon.set_from_icon_name(icon)
        for c in ("success", "warning"):
            self.status_icon.remove_css_class(c)
        if css:
            self.status_icon.add_css_class(css)

    # ---- before/after test -----------------------------------------------

    def _record(self) -> None:
        self._stop_playing()
        self._forget_test()
        device = self.profile.mic.device
        ends = time.monotonic() + TEST_SECONDS
        self.test_btn.set_sensitive(False)

        def tick() -> bool:
            left = max(0, int(ends - time.monotonic()) + 1)
            self.test_row.set_subtitle(f"Recording, say something… {left}" if left else "Almost done…")
            return GLib.SOURCE_CONTINUE

        self._test_timer = GLib.timeout_add(200, tick)
        tick()

        def work():
            files = self.ctl.mic.record_test(device, TEST_SECONDS)
            return [(path, *read_wav(path)) for path in files]

        self.ctl.run_async(work, self._recorded)

    def _recorded(self, res) -> None:
        GLib.source_remove(self._test_timer)
        self._test_timer = 0
        self.after_change()
        if isinstance(res, Exception):
            self.test_row.set_subtitle(GLib.markup_escape_text(str(res)))
            return
        if not self.get_mapped():
            self._forget_test()
            return
        for key, (path, data, rate) in zip(("before", "after"), res):
            row, wave, _play, info = self.waves[key]
            self._files[key] = path
            self._durations[key] = data.shape[1] / rate
            wave.set_samples(data[0])
            info.set_label(f"Background {noise_floor_db(data[0], rate):.0f} dB")
            row.set_visible(True)
        self.test_btn.set_label("Record again")

    def _forget_test(self) -> None:
        for row, *_rest in self.waves.values():
            row.set_visible(False)
        self._files.clear()
        self.ctl.mic.forget_test()

    def _set_play_icon(self, key: str, playing: bool) -> None:
        button = self.waves[key][2]
        button.set_icon_name("media-playback-stop-symbolic" if playing else "media-playback-start-symbolic")
        what = "without" if key == "before" else "with"
        button.set_tooltip_text("Stop" if playing else f"Play the recording {what} cleanup")

    def _toggle_play(self, key: str) -> None:
        was_playing = self._player is not None and self._player[0] == key
        self._stop_playing()
        if was_playing or key not in self._files:
            return
        proc = host.spawn(["pw-play", str(self._files[key])])
        if proc is None:
            return
        self._player = (key, proc)
        self._set_play_icon(key, True)
        started = time.monotonic()

        def tick() -> bool:
            if proc.poll() is not None:
                self._play_timer = 0
                self._stop_playing()
                return GLib.SOURCE_REMOVE
            self.waves[key][1].set_progress(min(1.0, (time.monotonic() - started) / self._durations[key]))
            return GLib.SOURCE_CONTINUE

        self._play_timer = GLib.timeout_add(50, tick)

    def _stop_playing(self) -> None:
        if self._play_timer:
            GLib.source_remove(self._play_timer)
            self._play_timer = 0
        if self._player is not None:
            key, proc = self._player
            self._player = None
            if proc.poll() is None:
                proc.terminate()
            self.waves[key][1].set_progress(None)
            self._set_play_icon(key, False)
