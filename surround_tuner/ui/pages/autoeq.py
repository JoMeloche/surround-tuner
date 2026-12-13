"""Auto EQ: correct headphones from the AutoEq database, or speakers from a
published or measured frequency response."""

from __future__ import annotations

from pathlib import Path

import numpy as np
from gi.repository import Adw, Gio, GLib, Gtk

from ...autoeq import database, parse
from ...autoeq.fit import autoeq_from_response
from ...dsp import eqfit
from ...engine import measure
from ...engine.graph import suggested_preamp_db
from ...model import CHANNEL_LABELS, MAIN_CHANNELS, MODE_HEADPHONES
from ..widgets import theme
from ..widgets.eq_curve import EqCurve
from .base import Page

TARGETS = [("flat", "Flat"), ("house", "House curve (warm)"), ("harman", "Harman (headphones)")]
IN_ROOM = (0.20, 0.74, 0.82)


class AutoEqPage(Page):
    page_id = "autoeq"
    page_title = "Auto EQ"
    page_icon = "st-autoeq-symbolic"

    def __init__(self, ctl) -> None:
        super().__init__(ctl)
        self._index: list[database.Headphone] | None = None
        self._search_timer = 0
        self._result_rows: list[Gtk.Widget] = []
        self.response: np.ndarray | None = None
        self.response_name = ""
        self.target = "flat"
        self.max_boost = 6.0
        self.apply_to = "ALL"
        self.bands = []
        self.preamp = 0.0
        self.room = measure.RoomData.load()

        # ---- speakers -------------------------------------------------------
        spk = Adw.PreferencesGroup(
            title="Speakers",
            description="Load your speakers' own frequency response (a manufacturer or review "
                        "measurement, or a REW export) and fit an EQ that brings it to a target curve. "
                        "This corrects the speakers themselves; room correction then handles your room.",
        )
        self.file_row = Adw.ActionRow(title="Response file", subtitle="FRD, TXT or CSV")
        load = Gtk.Button(label="Load file…", valign=Gtk.Align.CENTER)
        load.connect("clicked", lambda _b: self._choose_file())
        self.file_row.add_suffix(load)
        spk.add(self.file_row)
        targets = [("ALL", "All speakers")] + [(c, CHANNEL_LABELS[c]) for c in MAIN_CHANNELS]
        spk.add(self._combo_row("Speaker", targets, lambda v: self._set("apply_to", v)))
        self.add(spk)

        curve_group = Adw.PreferencesGroup()
        self.curve = EqCurve(height=260, db_min=-24, db_max=12)
        self.curve.editable = False
        self.curve.unfilled_labels = {"Target"}
        curve_group.add(self.curve)
        self.curve_note = Gtk.Label(xalign=0, wrap=True, margin_top=8)
        self.curve_note.add_css_class("dim-label")
        self.curve_note.add_css_class("caption")
        curve_group.add(self.curve_note)
        self.add(curve_group)

        spk = Adw.PreferencesGroup()
        spk.add(self._combo_row("Target", TARGETS, lambda v: self._set("target", v)))
        boost_adj = Gtk.Adjustment(lower=0, upper=12, step_increment=0.5, page_increment=3, value=self.max_boost)
        boost = Adw.SpinRow(title="Maximum boost", subtitle="dB", adjustment=boost_adj, digits=1)
        boost_adj.connect("value-changed", lambda a: self._set("max_boost", a.get_value()))
        spk.add(boost)
        self.apply_row = self.button_row("Apply", "Load a response file first", "Apply EQ",
                                         self._apply_speakers, css="suggested-action")
        self.apply_row.set_sensitive(False)
        spk.add(self.apply_row)
        self.current_row = self.button_row("Current speaker correction", "", "Remove",
                                           self._remove_speakers, icon="user-trash-symbolic")
        spk.add(self.current_row)
        self.add(spk)

        # ---- working with room correction ---------------------------------------
        combo = Adw.PreferencesGroup(title="With room correction")
        self.room_row = Adw.ActionRow(title="", subtitle="")
        self.room_row.set_subtitle_lines(0)
        self.room_icon = Gtk.Image(icon_name="st-room-symbolic", valign=Gtk.Align.CENTER)
        self.room_row.add_prefix(self.room_icon)
        combo.add(self.room_row)
        self.handover_row = self.spin(
            "Handover", "Hz. Room correction works below it, Auto EQ above it. "
            "Raise it if your Auto EQ file is unreliable", 100, 20000, 50, 0,
            lambda: self.profile.room.handover_hz, self._set_handover)
        combo.add(self.handover_row)
        self.combo_group = combo
        self.add(combo)

        # ---- headphones ------------------------------------------------------
        hp = Adw.PreferencesGroup(
            title="Headphones",
            description="Correct your headphones with a profile from the AutoEq database "
                        "(over 8,000 models). Applied to the headphone output.",
        )
        self.search = Adw.EntryRow(title="Search for your headphones")
        self.search.connect("changed", self._search_changed)
        self.hp_row = self.button_row("Current headphone correction", "", "Remove",
                                      self._remove_headphone, icon="user-trash-symbolic")
        hp.add(self.hp_row)
        hp.add(self.search)
        self.add(hp)
        self.results = Adw.PreferencesGroup()
        self.add(self.results)

        self.refresh()

    # ---- helpers --------------------------------------------------------------

    def _combo_row(self, title, options, on_change) -> Adw.ComboRow:
        row = Adw.ComboRow(title=title, model=Gtk.StringList.new([label for _, label in options]))
        values = [v for v, _ in options]
        row.connect("notify::selected", lambda r, _p: on_change(values[r.get_selected()]))
        return row

    def _toast(self, text: str) -> None:
        root = self.get_root()
        if root is not None and hasattr(root, "toast"):
            root.toast(text)

    # ---- headphones -----------------------------------------------------------

    def _search_changed(self, entry) -> None:
        if self._search_timer:
            GLib.source_remove(self._search_timer)
        self._search_timer = GLib.timeout_add(300, self._run_search)

    def _run_search(self) -> bool:
        self._search_timer = 0
        query = self.search.get_text().strip()
        if len(query) < 2:
            self._show_results([], "")
            return GLib.SOURCE_REMOVE
        if self._index is None:
            self._show_message("Loading the AutoEq database…")
            self.ctl.run_async(database.load_index, self._index_loaded)
        else:
            self._show_results(database.search(self._index, query, limit=8), query)
        return GLib.SOURCE_REMOVE

    def _index_loaded(self, result) -> None:
        if isinstance(result, Exception):
            self._show_message("Couldn't load the AutoEq database. Check your internet connection.")
            return
        self._index = result
        self._run_search()

    def _clear_results(self) -> None:
        for row in self._result_rows:
            self.results.remove(row)
        self._result_rows = []

    def _show_message(self, text: str) -> None:
        self._clear_results()
        row = Adw.ActionRow(title=text)
        self.results.add(row)
        self._result_rows.append(row)

    def _show_results(self, hits: list[database.Headphone], query: str) -> None:
        self._clear_results()
        if query and not hits:
            self._show_message(f"No headphones match “{query}”")
            return
        for h in hits:
            row = Adw.ActionRow(title=GLib.markup_escape_text(h.name),
                                subtitle=GLib.markup_escape_text(h.source))
            btn = Gtk.Button(label="Apply", valign=Gtk.Align.CENTER)
            btn.add_css_class("flat")
            btn.connect("clicked", lambda _b, h=h: self._apply_headphone(h))
            row.add_suffix(btn)
            self.results.add(row)
            self._result_rows.append(row)

    def _apply_headphone(self, h: database.Headphone) -> None:
        def done(result) -> None:
            if isinstance(result, Exception) or not result[0]:
                self._toast(f"Couldn't download the EQ for {h.name}")
                return
            bands, preamp = result
            self.profile.headphones.eq = bands
            self.profile.headphones.eq_name = h.name
            if self.profile.mode == MODE_HEADPHONES:
                self.profile.preamp_db = min(self.profile.preamp_db, preamp)
            self._changed_everywhere()
            where = "" if self.profile.mode == MODE_HEADPHONES else \
                ". Switch “Listening with” to headphones on the Overview page to use it"
            self._toast(f"Applied {h.name} ({len(bands)} bands){where}")

        self.ctl.run_async(lambda: database.download_eq(h), done)

    # ---- speakers ---------------------------------------------------------------

    def _choose_file(self) -> None:
        dialog = Gtk.FileDialog(title="Choose a frequency response file")
        filt = Gtk.FileFilter(name="Frequency response (FRD, TXT, CSV)")
        for pattern in ("*.frd", "*.txt", "*.csv", "*.FRD", "*.TXT", "*.CSV"):
            filt.add_pattern(pattern)
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(filt)
        dialog.set_filters(filters)

        def done(dlg, res) -> None:
            try:
                f = dlg.open_finish(res)
            except GLib.Error:
                return
            if f and f.get_path():
                self.load_file(f.get_path())

        dialog.open(self.get_root(), None, done)

    def load_file(self, path: str) -> None:
        try:
            response = parse.load_response(path)
        except (OSError, ValueError) as exc:
            self._toast(f"Couldn't read that file: {exc}")
            return
        grid = parse.GRID
        mid = (grid >= 300) & (grid <= 3000)
        self.response = response - float(np.mean(response[mid]))
        self.response_name = Path(path).name
        self.file_row.set_subtitle(self.response_name)
        self._refit()

    def _set(self, attr: str, value) -> None:
        setattr(self, attr, value)
        self._sync_status()
        self._refit()

    def _changed_everywhere(self) -> None:
        self.ctl.changed()
        for page in self.get_root().pages:
            if page is not self:
                page.refresh()
        self.refresh()

    def _refit(self) -> None:
        if self.response is not None:
            opt = eqfit.FitOptions(f_lo=self._f_lo(), f_hi=16000.0, max_bands=10, max_boost_db=self.max_boost)
            self.bands, self.preamp = autoeq_from_response(parse.GRID, self.response, self.target, opt)
            above = f" above {opt.f_lo:.0f} Hz" if opt.f_lo > 20 else ""
            self.apply_row.set_subtitle(f"{len(self.bands)} bands{above}, preamp {self.preamp:+.1f} dB")
            self.apply_row.set_sensitive(True)
        self._redraw()

    # ---- state ------------------------------------------------------------------------

    def _f_lo(self) -> float:
        """With room correction on, the room below the handover is its job,
        so Auto EQ fits the speaker only above it."""
        if self.profile.room.enabled and measure.usable(self.room):
            return self.profile.room.handover_hz
        return 20.0

    def _channels(self) -> list[str]:
        return list(MAIN_CHANNELS) if self.apply_to == "ALL" else [self.apply_to]

    def _shown_channel(self) -> str:
        """The speaker whose in-room curves are drawn."""
        chans = self._channels()
        measured = [c for c in chans if c in measure.usable(self.room)]
        return (measured or chans)[0]

    def refresh(self) -> None:
        self.room = measure.RoomData.load()
        self._sync_status()
        super().refresh()

    def _sync_status(self) -> None:
        p = self.profile
        # Speaker correction on the selected speaker(s).
        with_eq = [c for c in self._channels() if p.speakers[c].speaker_eq]
        if not with_eq:
            self.current_row.set_subtitle("None")
        else:
            sources = {p.speakers[c].speaker_eq_source or "a response file" for c in with_eq}
            where = ("all speakers" if len(with_eq) == len(MAIN_CHANNELS)
                     else ", ".join(CHANNEL_LABELS[c].lower() for c in with_eq))
            self.current_row.set_subtitle(
                GLib.markup_escape_text(f"From {', '.join(sorted(sources))}, on {where}"))
        self.current_row.set_sensitive(bool(with_eq))

        hp = p.headphones
        self.hp_row.set_subtitle(GLib.markup_escape_text(
            f"{hp.eq_name or 'Custom'} ({len(hp.eq)} bands)" if hp.eq else "None"))
        self.hp_row.set_sensitive(bool(hp.eq))

        # How Auto EQ and room correction combine.
        good = measure.usable(self.room)
        if not good:
            self.room_row.set_title("No room measurement yet")
            self.room_row.set_subtitle(
                "Measure on the Room correction page. Room correction will then work on top of "
                "Auto EQ automatically, so nothing is corrected twice.")
            self.handover_row.set_visible(False)
            return
        self.handover_row.set_visible(True)
        when = f"Measured {self.room.measured_at}"
        if not p.room.enabled:
            self.room_row.set_title("Room correction is turned off")
            self.room_row.set_subtitle(f"{when}. Turn it on in Room correction to add it on top of Auto EQ.")
        elif any(p.speakers[c].speaker_eq for c in good):
            self.room_row.set_title("Working together")
            self.room_row.set_subtitle(
                f"{when}. Below {p.room.handover_hz:.0f} Hz room correction fixes the room, above it "
                "Auto EQ fixes the speaker. Room correction re-fits on top of Auto EQ, so nothing is "
                "corrected twice, and speaker levels stay matched.")
        else:
            self.room_row.set_title("Room correction is on")
            self.room_row.set_subtitle(
                f"{when}. Auto EQ fits the speaker above {p.room.handover_hz:.0f} Hz and room "
                "correction re-fits on top of it automatically, so nothing is corrected twice.")

    def _set_handover(self, value: float) -> None:
        if value == self.profile.room.handover_hz:
            return  # the row showing the current value, not a change
        self.profile.room.handover_hz = value
        measure.refit_room_eq(self.profile, self.room)
        for page in self.get_root().pages if self.get_root() else []:
            if page is not self:
                page.refresh()
        self._sync_status()
        self._refit()

    def after_change(self) -> None:
        self._redraw()

    # ---- drawing ---------------------------------------------------------------------------

    def _redraw(self) -> None:
        grid = self.curve._freqs
        lg = np.log(measure.GRID)
        curves = []
        target = eqfit.target_curve(grid, self.target)
        ch = self._shown_channel()
        spk = self.profile.speakers[ch]
        # The correction to show: the fitted one waiting to be applied, or
        # the one in use.
        preview = self.bands if self.response is not None else spk.speaker_eq
        if self.response is not None:
            measured = np.interp(np.log(grid), np.log(parse.GRID), self.response)
            curves.append((measured, theme.WARM, "Speaker"))
            curves.append((eqfit.predicted(grid, measured, self.bands), theme.ACCENT_2, "Speaker + Auto EQ"))
        notes = []
        if ch in measure.usable(self.room):
            c = measure.correction_for(self.profile, self.room, ch, speaker_eq=preview)
            room_bands = c.bands if self.profile.room.enabled else []
            after = eqfit.predicted(measure.GRID, c.with_speaker, room_bands)
            curves.append((np.interp(np.log(grid), lg, c.measured), IN_ROOM, "In room"))
            curves.append((np.interp(np.log(grid), lg, after), theme.GREEN, "In room, corrected"))
            name = CHANNEL_LABELS[ch].lower()
            parts = []
            if preview:
                parts.append(f"{len(preview)} Auto EQ bands")
            if room_bands:
                parts.append(f"{len(room_bands)} room EQ bands up to {c.f_hi:.0f} Hz")
            pending = " (preview, not applied yet)" if self.response is not None and self.bands else ""
            notes.append(f"In-room curves: {name}, from your room measurement. "
                         f"Corrected with {' + '.join(parts) or 'no EQ'}{pending}.")
        elif self.room is None or not self.room.channels:
            notes.append("Measure your room to see how the speaker sounds at your seat.")
        if self.response is None and not spk.speaker_eq:
            notes.append("Load your speaker's response file to correct the speaker itself.")
        curves.append((target, theme.fg(0.45)[:3], "Target"))
        self.curve.background_curves = curves
        self.curve_note.set_label(" ".join(notes))
        self.curve_note.set_visible(bool(notes))
        self.curve.queue_draw()

    # ---- applying -----------------------------------------------------------------------------

    def _apply_speakers(self) -> None:
        if not self.bands:
            return
        chans = self._channels()
        measure.set_speaker_eq(self.profile, self.room, chans, self.bands, self.response_name)
        self.profile.preamp_db = min(self.profile.preamp_db, suggested_preamp_db(self.profile))
        where = "all speakers" if self.apply_to == "ALL" else CHANNEL_LABELS[self.apply_to].lower()
        # The fit is applied; show what is in use from now on.
        self.response = None
        self.bands = []
        self.file_row.set_subtitle("FRD, TXT or CSV")
        self.apply_row.set_subtitle("Load a response file first")
        self.apply_row.set_sensitive(False)
        self._changed_everywhere()
        extra = " Room correction re-fitted on top." if measure.usable(self.room) and self.profile.room.enabled else ""
        self._toast(f"Applied Auto EQ to {where}.{extra}")

    def _remove_speakers(self) -> None:
        measure.set_speaker_eq(self.profile, self.room, self._channels(), [], "")
        self._changed_everywhere()
        self._toast("Speaker correction removed")

    def _remove_headphone(self) -> None:
        self.profile.headphones.eq = []
        self.profile.headphones.eq_name = ""
        self._changed_everywhere()
