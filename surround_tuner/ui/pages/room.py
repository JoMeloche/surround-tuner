"""Room correction with a microphone."""

from __future__ import annotations

import shutil
import threading
import time
from pathlib import Path

import numpy as np
from gi.repository import Adw, GLib, Gtk

from ... import paths
from ...dsp import eqfit, sweep
from ...engine import measure
from ...model import CHANNEL_LABELS, CHANNELS
from ..widgets import theme
from ..widgets.eq_curve import EqCurve
from .base import Page


class RoomPage(Page):
    page_id = "room"
    page_title = "Room correction"
    page_icon = "st-room-symbolic"

    def __init__(self, ctl) -> None:
        super().__init__(ctl)
        rc = lambda: self.profile.room  # noqa: E731
        self.room = measure.RoomData.load()
        self.sources: list = []
        self._measurement: measure.Measurement | None = None
        self._progress_timer = 0
        self.channel = "FL"

        # ---- microphone ------------------------------------------------------
        mic = Adw.PreferencesGroup(
            title="Microphone",
            description="Put the microphone at your usual seat, at ear height, pointing at the ceiling. "
                        "A measurement microphone (like a miniDSP UMIK-1) gives the best results, but a "
                        "headset or webcam mic still gets levels and distances right.",
        )
        refresh = Gtk.Button(icon_name="view-refresh-symbolic", valign=Gtk.Align.CENTER,
                             tooltip_text="Look for microphones again")
        refresh.add_css_class("flat")
        refresh.connect("clicked", lambda _b: self._load_sources())
        mic.set_header_suffix(refresh)
        self.source_model = Gtk.StringList()
        self.source_row = Adw.ComboRow(title="Microphone", model=self.source_model)
        mic.add(self.source_row)
        self.cal_row = Adw.ActionRow(title="Calibration file", subtitle="")
        cal_pick = Gtk.Button(label="Choose…", valign=Gtk.Align.CENTER)
        cal_pick.connect("clicked", lambda _b: self._choose_calibration())
        cal_clear = Gtk.Button(icon_name="edit-clear-symbolic", valign=Gtk.Align.CENTER, tooltip_text="No calibration")
        cal_clear.add_css_class("flat")
        cal_clear.connect("clicked", lambda _b: self._set_calibration(None))
        self.cal_row.add_suffix(cal_clear)
        self.cal_row.add_suffix(cal_pick)
        self._syncs.append(self._sync_cal)
        mic.add(self.cal_row)
        self.add(mic)

        # ---- measuring -------------------------------------------------------
        run = Adw.PreferencesGroup(
            title="Measure",
            description="Each connected speaker plays a short sweep, one after the other (about 5 seconds "
                        "each). Keep the room quiet. Measuring 2 or 3 more positions around your seat "
                        "makes the correction work for the whole sofa.",
        )
        run.add(self.spin("Sweep volume", "dBFS. Raise it if the result says the mic barely heard a speaker",
                          -36, -3, 1, 0, lambda: rc().sweep_level_db,
                          lambda v: setattr(rc(), "sweep_level_db", v)))
        self.start_row = Adw.ActionRow(title="Main listening position")
        self.start_btn = Gtk.Button(label="Start measuring", valign=Gtk.Align.CENTER)
        self.start_btn.add_css_class("suggested-action")
        self.start_btn.connect("clicked", lambda _b: self._start(main=True))
        self.start_row.add_suffix(self.start_btn)
        run.add(self.start_row)
        self.more_row = Adw.ActionRow(title="Another position", subtitle="Averaged with the main one")
        self.more_btn = Gtk.Button(label="Measure", valign=Gtk.Align.CENTER)
        self.more_btn.connect("clicked", lambda _b: self._start(main=False))
        self.more_row.add_suffix(self.more_btn)
        run.add(self.more_row)

        self.progress_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin_top=12)
        self.progress = Gtk.ProgressBar()
        self.progress_label = Gtk.Label(xalign=0)
        self.progress_label.add_css_class("dim-label")
        cancel = Gtk.Button(label="Cancel", halign=Gtk.Align.START)
        cancel.connect("clicked", lambda _b: self._measurement and self._measurement.cancel())
        self.progress_box.append(self.progress_label)
        self.progress_box.append(self.progress)
        self.progress_box.append(cancel)
        self.progress_box.set_visible(False)
        run.add(self.progress_box)
        self.add(run)

        # ---- results -----------------------------------------------------------
        self.results = Adw.PreferencesGroup(title="Results")
        self.results.add(self.switch("Room correction", "Turn it off to hear the difference",
                                     lambda: rc().enabled, lambda v: setattr(rc(), "enabled", v)))
        self.channel_row = Adw.ComboRow(title="Speaker")
        self.channel_row.connect("notify::selected", self._channel_changed)
        self.results.add(self.channel_row)
        self.curve = EqCurve(height=260, db_min=-24, db_max=12)
        self.curve.editable = False
        self.curve.unfilled_labels = {"Target"}
        self.results.add(self.curve)
        self.summary = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, margin_top=12)
        self.summary.add_css_class("boxed-list")
        self.results.add(self.summary)
        # Shown when the measurement says the crossover is too low (or high)
        # for these speakers.
        self.xover_row = Adw.ActionRow(title="Crossover", margin_top=12)
        self.xover_row.add_css_class("property")
        self.xover_btn = Gtk.Button(valign=Gtk.Align.CENTER)
        self.xover_btn.add_css_class("suggested-action")
        self.xover_btn.connect("clicked", lambda _b: self._use_crossover())
        self.xover_row.add_suffix(self.xover_btn)
        self.xover_box = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self.xover_box.add_css_class("boxed-list")
        self.xover_box.append(self.xover_row)
        self.results.add(self.xover_box)
        self.add(self.results)

        tune = self.tune = Adw.PreferencesGroup(title="Correction settings",
                                    description="Changes here re-fit the EQ from the saved measurement.")
        tune.add(self.combo("Target", "", [("flat", "Flat"), ("house", "Warm (house curve)")],
                            lambda: rc().target, lambda v: self._refit(setattr(rc(), "target", v))))
        tune.add(self.spin("Maximum boost", "dB. Cuts are always allowed", 0, 6, 0.5, 1,
                           lambda: rc().max_boost_db, lambda v: self._refit(setattr(rc(), "max_boost_db", v))))
        tune.add(self.spin("Correct up to", "Hz. Many people prefer correcting only below 500 Hz",
                           200, 20000, 100, 0, lambda: rc().max_freq_hz,
                           lambda v: self._refit(setattr(rc(), "max_freq_hz", v))))
        tune.add(self.spin("Bands per speaker", "", 1, 12, 1, 0, lambda: rc().max_bands,
                           lambda v: self._refit(setattr(rc(), "max_bands", int(v)))))
        self.add(tune)

        self._load_sources()
        self.refresh()

    # ---- state -----------------------------------------------------------

    def refresh(self) -> None:
        super().refresh()
        self._show_results()

    def _busy(self, busy: bool) -> None:
        self.start_btn.set_sensitive(not busy)
        self.more_btn.set_sensitive(not busy and self.room is not None)
        self.progress_box.set_visible(busy)

    def _load_sources(self) -> None:
        def done(sources) -> None:
            if isinstance(sources, Exception):
                sources = []
            self.sources = sources
            self.source_model.splice(0, self.source_model.get_n_items(),
                                     [s.description for s in sources] or ["No microphone found"])
            # Prefer a measurement mic or USB mic over built-in ones.
            for i, s in enumerate(sources):
                if any(k in s.description.lower() for k in ("umik", "measure", "usb")):
                    self.source_row.set_selected(i)
                    break
        self.ctl.run_async(measure.list_sources, done)

    # ---- calibration --------------------------------------------------------

    def _sync_cal(self) -> None:
        cal = self.profile.room.mic_calibration
        self.cal_row.set_subtitle(Path(cal).name if cal else "None (optional, for measurement microphones)")

    def _set_calibration(self, path: str | None) -> None:
        if path:
            try:
                measure.load_calibration(path)
            except (OSError, ValueError) as exc:
                self.get_root().toast(f"Can't read that calibration file: {exc}")
                return
        self.profile.room.mic_calibration = path
        self._sync_cal()
        self.ctl.changed()

    def _choose_calibration(self) -> None:
        dialog = Gtk.FileDialog(title="Choose the microphone calibration file")

        def done(dlg, res) -> None:
            try:
                f = dlg.open_finish(res)
            except GLib.Error:
                return
            if f and f.get_path():
                dest = paths.measurement_dir() / Path(f.get_path()).name
                dest.parent.mkdir(parents=True, exist_ok=True)
                if Path(f.get_path()).resolve() != dest.resolve():
                    shutil.copyfile(f.get_path(), dest)
                self._set_calibration(str(dest))

        dialog.open(self.get_root(), None, done)

    # ---- measuring ------------------------------------------------------------

    def _start(self, main: bool) -> None:
        i = self.source_row.get_selected()
        if not self.sources or i >= len(self.sources):
            self.get_root().toast("Connect a microphone first")
            return
        source = self.sources[i].name
        channels = [c for c in CHANNELS if self.profile.speakers[c].enabled]
        plan = sweep.Plan(channels=channels)
        started = time.monotonic()
        total = plan.duration_s + 3
        self._busy(True)
        self.progress.set_fraction(0)
        self.progress_label.set_label("Getting ready…")

        def tick() -> bool:
            elapsed = time.monotonic() - started
            self.progress.set_fraction(min(0.99, elapsed / total))
            k = int((elapsed - 1.3 - plan.lead_s) // (plan.sweep_s + plan.gap_s))
            if 0 <= k < len(channels):
                self.progress_label.set_label(f"Measuring {CHANNEL_LABELS[channels[k]].lower()}…")
            return GLib.SOURCE_CONTINUE

        self._progress_timer = GLib.timeout_add(200, tick)
        snapshot = self.profile
        self._measurement = measure.Measurement()
        m = self._measurement

        def work() -> None:
            try:
                cal = measure.load_calibration(snapshot.room.mic_calibration)
                results = m.run(snapshot, source, channels)
                room = measure.add_results(None if main else self.room, results, cal, main,
                                           calibrated=bool(snapshot.room.mic_calibration))
                room.save()
                GLib.idle_add(self._finished, room, None)
            except Exception as exc:  # shown to the user
                GLib.idle_add(self._finished, None, str(exc))

        threading.Thread(target=work, daemon=True).start()

    def _finished(self, room, error) -> bool:
        if self._progress_timer:
            GLib.source_remove(self._progress_timer)
            self._progress_timer = 0
        self._measurement = None
        self._busy(False)
        if error:
            self.get_root().toast(f"Measurement failed: {error}")
            return GLib.SOURCE_REMOVE
        self.room = room
        skipped = measure.apply_to_profile(self.profile, room)
        self.ctl.changed()
        for page in self.get_root().pages:
            if page is not self:
                page.refresh()
        self.refresh()
        if skipped:
            names = ", ".join(CHANNEL_LABELS[c].lower() for c in skipped)
            self.get_root().toast(f"The mic barely heard: {names}. Check them and measure again.")
        else:
            self.get_root().toast("Room correction applied")
        return GLib.SOURCE_REMOVE

    def _refit(self, _ignored=None) -> None:
        if self.room is None:
            return
        measure.refit_room_eq(self.profile, self.room)
        self._show_results()

    # ---- results ------------------------------------------------------------------

    def _channel_changed(self, row, _p) -> None:
        chans = list(self.room.channels) if self.room else []
        i = row.get_selected()
        if 0 <= i < len(chans):
            self.channel = chans[i]
            self._draw_curve()

    def _show_results(self) -> None:
        has = self.room is not None and bool(self.room.channels)
        self.results.set_visible(has)
        self.tune.set_visible(has)
        self.more_btn.set_sensitive(has)
        if not has:
            return
        desc = (f"Measured {self.room.measured_at}, {self.room.positions} position"
                f"{'s' if self.room.positions != 1 else ''}.")
        if self.room.positions == 1:
            desc += " Add 2 or 3 more positions around your seat for a correction that holds up off-centre."
        if not self.room.calibrated:
            desc += (f" Measured without a mic calibration, so room EQ stays below "
                     f"{self.profile.room.handover_hz:.0f} Hz, where the room matters most and the mic's "
                     f"own colour least.")
        self.results.set_description(desc)
        chans = list(self.room.channels)
        self.channel_row.set_model(Gtk.StringList.new([CHANNEL_LABELS[c] for c in chans]))
        if self.channel in chans:
            self.channel_row.set_selected(chans.index(self.channel))
        while (child := self.summary.get_first_child()) is not None:
            self.summary.remove(child)
        for ch in chans:
            d = self.room.channels[ch]
            spk = self.profile.speakers[ch]
            if d.snr_db < measure.MIN_SNR_DB:
                sub = f"Not used: the mic barely heard it ({d.snr_db:.0f} dB above noise)"
            else:
                opt = measure.fit_options(self.profile, ch, calibrated=self.room.calibrated)
                sub = (f"Level {spk.level_db:+.1f} dB · {spk.distance_m:.2f} m · "
                       f"{len(spk.room_eq)} room EQ band{'s' if len(spk.room_eq) != 1 else ''} "
                       f"{opt.f_lo:.0f}–{opt.f_hi:.0f} Hz")
                if spk.speaker_eq:
                    sub += f", on top of Auto EQ ({len(spk.speaker_eq)} bands)"
            row = Adw.ActionRow(title=CHANNEL_LABELS[ch], subtitle=sub)
            self.summary.append(row)
        self._show_crossover()
        self._draw_curve()

    def _suggested_crossover(self) -> float | None:
        s = measure.suggested_crossover(self.profile, self.room)
        current = self.profile.bass.crossover_hz
        # Only worth suggesting when it is a real step away.
        return s if s is not None and abs(np.log2(s / current)) > 0.2 else None

    def _show_crossover(self) -> None:
        s = self._suggested_crossover()
        self.xover_box.set_visible(s is not None)
        if s is None:
            return
        current = self.profile.bass.crossover_hz
        lower = s > current
        effect = ("the range between them is thin: nothing plays it fully" if lower
                  else "the subwoofer plays bass your speakers could handle")
        self.xover_row.set_subtitle(
            f"Your speakers fall away below about {s:.0f} Hz, so with the crossover at {current:.0f} Hz {effect}. "
            f"Suggested: {s:.0f} Hz.")
        self.xover_btn.set_label(f"Use {s:.0f} Hz")

    def _use_crossover(self) -> None:
        s = self._suggested_crossover()
        if s is None:
            return
        self.profile.bass.crossover_hz = s
        # Room EQ for small speakers starts at the crossover, so re-fit.
        measure.refit_room_eq(self.profile, self.room)
        self.ctl.changed()
        self.refresh()
        self.get_root().toast(f"Crossover set to {s:.0f} Hz and room correction re-fitted")

    def _draw_curve(self) -> None:
        if not self.room or self.channel not in self.room.channels:
            return
        c = measure.correction_for(self.profile, self.room, self.channel)
        c.bands = self.profile.speakers[self.channel].room_eq
        after = eqfit.predicted(measure.GRID, c.with_speaker, c.bands)
        # EqCurve draws on its own frequency points; resample onto them.
        f = self.curve._freqs
        lg = np.log(measure.GRID)

        def on_curve(y):
            return np.interp(np.log(f), lg, y)

        curves = [(on_curve(c.measured), theme.WARM, "Measured")]
        if self.profile.speakers[self.channel].speaker_eq:
            curves.append((on_curve(c.with_speaker), theme.ACCENT_2, "With Auto EQ"))
        curves += [
            (on_curve(c.target), theme.fg(0.5)[:3], "Target"),
            (on_curve(after), theme.ACCENT, "Corrected"),
        ]
        self.curve.background_curves = curves
        self.curve.queue_draw()
