"""Auto EQ: correct headphones from the AutoEq database, or speakers from a
published or measured frequency response."""

from __future__ import annotations

from pathlib import Path

import numpy as np
from gi.repository import Adw, Gio, GLib, Gtk

from ...autoeq import database, parse
from ...autoeq.fit import autoeq_from_response
from ...dsp import eqfit
from ...model import CHANNEL_LABELS, CHANNELS, MODE_HEADPHONES
from ..widgets import theme
from ..widgets.eq_curve import EqCurve
from .base import Page

TARGETS = [("flat", "Flat"), ("house", "House curve (warm)"), ("harman", "Harman (headphones)")]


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

        # ---- speakers -------------------------------------------------------
        spk = Adw.PreferencesGroup(
            title="Speakers",
            description="Load your speakers' frequency response (a manufacturer or review "
                        "measurement, or a REW export) and fit an EQ that brings it to a target curve.",
        )
        self.file_row = Adw.ActionRow(title="Response file", subtitle="FRD, TXT or CSV")
        load = Gtk.Button(label="Load file…", valign=Gtk.Align.CENTER)
        load.connect("clicked", lambda _b: self._choose_file())
        self.file_row.add_suffix(load)
        spk.add(self.file_row)

        self.add(spk)
        curve_group = Adw.PreferencesGroup()
        self.curve = EqCurve(height=240)
        self.curve.editable = False
        self.curve.unfilled_labels = {"Target"}
        curve_group.add(self.curve)
        self.add(curve_group)
        spk = Adw.PreferencesGroup()

        spk.add(self._combo_row("Target", TARGETS, lambda v: self._set("target", v)))
        boost_adj = Gtk.Adjustment(lower=0, upper=12, step_increment=0.5, page_increment=3, value=self.max_boost)
        boost = Adw.SpinRow(title="Maximum boost", subtitle="dB", adjustment=boost_adj, digits=1)
        boost_adj.connect("value-changed", lambda a: self._set("max_boost", a.get_value()))
        spk.add(boost)
        targets = [("ALL", "All speakers")] + [(c, CHANNEL_LABELS[c]) for c in CHANNELS]
        spk.add(self._combo_row("Apply to", targets, lambda v: setattr(self, "apply_to", v)))
        self.apply_row = self.button_row("Apply", "Fit an EQ first", "Apply EQ", self._apply_speakers,
                                         css="suggested-action")
        self.apply_row.set_sensitive(False)
        spk.add(self.apply_row)
        self.add(spk)
        # ---- headphones ------------------------------------------------------
        hp = Adw.PreferencesGroup(
            title="Headphones",
            description="Correct your headphones with a profile from the AutoEq database "
                        "(over 8,000 models). Applied to the headphone output.",
        )
        self.search = Adw.EntryRow(title="Search for your headphones")
        self.search.connect("changed", self._search_changed)
        hp.add(self.search)
        self.add(hp)
        self.results = Adw.PreferencesGroup()
        self.add(self.results)

        self._redraw()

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
            self.profile.master_eq = bands
            self.profile.preamp_db = preamp
            self.ctl.changed()
            for page in self.get_root().pages:
                if page is not self:
                    page.refresh()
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
        self._refit()

    def _refit(self) -> None:
        if self.response is not None:
            opt = eqfit.FitOptions(f_lo=20.0, f_hi=16000.0, max_bands=10, max_boost_db=self.max_boost)
            self.bands, self.preamp = autoeq_from_response(parse.GRID, self.response, self.target, opt)
            self.apply_row.set_subtitle(f"{len(self.bands)} bands, preamp {self.preamp:+.1f} dB")
            self.apply_row.set_sensitive(True)
        self._redraw()

    def _redraw(self) -> None:
        grid = self.curve._freqs
        curves = []
        target = eqfit.target_curve(grid, self.target)
        curves.append((target, theme.fg(0.45)[:3], "Target"))
        if self.response is not None:
            measured = np.interp(np.log(grid), np.log(parse.GRID), self.response)
            after = eqfit.predicted(grid, measured, self.bands)
            curves.insert(0, (measured, theme.WARM, "Measured"))
            curves.append((after, theme.ACCENT, "With EQ"))
        self.curve.background_curves = curves
        self.curve.queue_draw()

    def _apply_speakers(self) -> None:
        if not self.bands:
            return
        bands = [type(b)(**vars(b)) for b in self.bands]
        if self.apply_to == "ALL":
            self.profile.master_eq = bands
            where = "all speakers"
        else:
            self.profile.speakers[self.apply_to].eq = bands
            where = CHANNEL_LABELS[self.apply_to].lower()
        self.profile.preamp_db = min(self.profile.preamp_db, self.preamp)
        self.ctl.changed()
        for page in self.get_root().pages:
            if page is not self:
                page.refresh()
        self._toast(f"Applied {len(bands)} bands to {where}")
