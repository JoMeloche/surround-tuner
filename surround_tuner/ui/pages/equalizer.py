from __future__ import annotations

from gi.repository import Adw, Gtk

from ...engine.graph import suggested_preamp_db
from ...model import CHANNEL_LABELS, CHANNELS, EqBand
from ..widgets.eq_curve import EqCurve
from .base import Page

KIND_LABELS = [
    ("peaking", "Bell"),
    ("lowshelf", "Low shelf"),
    ("highshelf", "High shelf"),
    ("lowpass", "Low-pass"),
    ("highpass", "High-pass"),
    ("notch", "Notch"),
]
MAX_BANDS = 12


class EqualizerPage(Page):
    page_id = "eq"
    page_title = "Equalizer"
    page_icon = "st-equalizer-symbolic"

    def __init__(self, ctl) -> None:
        super().__init__(ctl)
        self.target = "ALL"

        head = Adw.PreferencesGroup(
            title="Equalizer",
            description="Drag the points to shape the sound, scroll over a point to change its "
                        "width, double-click to add a band.",
        )
        targets = [("ALL", "All speakers")] + [(c, CHANNEL_LABELS[c]) for c in CHANNELS]
        self.target_row = Adw.ComboRow(title="Apply to",
                                       model=Gtk.StringList.new([t for _, t in targets]))
        self._targets = [v for v, _ in targets]
        self.target_row.connect("notify::selected", self._target_changed)
        head.add(self.target_row)
        self.add(head)

        curve_group = Adw.PreferencesGroup()
        self.curve = EqCurve()
        self.curve.on_changed = self._curve_changed
        self.curve.on_selected = self._curve_selected
        self.curve.on_add = self._add_band
        curve_group.add(self.curve)
        self.add(curve_group)

        self.bands_group = Adw.PreferencesGroup(title="Bands")
        add = Gtk.Button(valign=Gtk.Align.CENTER)
        add.set_child(Adw.ButtonContent(icon_name="list-add-symbolic", label="Add band"))
        add.add_css_class("flat")
        add.connect("clicked", lambda _b: self._add_band(1000.0, 0.0))
        self.bands_group.set_header_suffix(add)
        self.add(self.bands_group)
        self._band_rows: list[Adw.ExpanderRow] = []
        self._band_syncs: list = []

        extra = Adw.PreferencesGroup()
        extra.add(self.button_row("Automatic headroom", "Lower the preamp so EQ boosts can't clip",
                                  "Set", self._auto_headroom))
        extra.add(self.button_row("Reset", "Remove every band from this EQ", "Reset",
                                  self._reset, css="destructive-action"))
        self.add(extra)
        self._rebuild()

    # ---- data ------------------------------------------------------------------

    def bands(self) -> list[EqBand]:
        if self.target == "ALL":
            return self.profile.master_eq
        return self.profile.speakers[self.target].eq

    def refresh(self) -> None:
        super().refresh()
        self._rebuild()

    def _target_changed(self, row, _p) -> None:
        self.target = self._targets[row.get_selected()]
        self.curve.select(None)
        self._rebuild()

    # ---- band list --------------------------------------------------------------

    def _rebuild(self) -> None:
        for row in self._band_rows:
            self.bands_group.remove(row)
        self._band_rows, self._band_syncs = [], []
        self.curve.set_bands(self.bands())
        if not self.bands():
            empty = Adw.ExpanderRow(title="No bands yet",
                                    subtitle="Add one with the button above or double-click the graph")
            empty.set_enable_expansion(False)
            self.bands_group.add(empty)
            self._band_rows.append(empty)
        for i, band in enumerate(self.bands()):
            row = self._band_row(i, band)
            self.bands_group.add(row)
            self._band_rows.append(row)
        self._loading = True
        for sync in self._band_syncs:
            sync()
        self._loading = False

    def _band_summary(self, band: EqBand) -> str:
        kind = dict(KIND_LABELS)[band.kind]
        text = f"{kind} · {band.freq:.0f} Hz"
        if band.kind in ("peaking", "lowshelf", "highshelf"):
            text += f" · {band.gain_db:+.1f} dB"
        if band.kind not in ("lowshelf", "highshelf"):
            text += f" · Q {band.q:.2f}"
        return text

    def _band_row(self, i: int, band: EqBand) -> Adw.ExpanderRow:
        row = Adw.ExpanderRow(title=f"Band {i + 1}")
        syncs = self._band_syncs

        def sync_summary() -> None:
            row.set_subtitle(self._band_summary(band))

        syncs.append(sync_summary)
        enable = Gtk.Switch(valign=Gtk.Align.CENTER, active=band.enabled)
        enable.connect("notify::active",
                       lambda s, _p: self._band_edit(lambda: setattr(band, "enabled", s.get_active())))
        row.add_suffix(enable)

        row.add_row(self.combo("Type", "", KIND_LABELS, lambda: band.kind,
                               lambda v: self._band_set(band, "kind", v), syncs))
        row.add_row(self.spin("Frequency", "Hz", 20, 20000, 10, 0, lambda: band.freq,
                              lambda v: self._band_set(band, "freq", v), syncs))
        row.add_row(self.spin("Gain", "dB", -18, 18, 0.5, 1, lambda: band.gain_db,
                              lambda v: self._band_set(band, "gain_db", v), syncs))
        row.add_row(self.spin("Q", "Higher is narrower", 0.1, 10, 0.05, 2, lambda: band.q,
                              lambda v: self._band_set(band, "q", v), syncs))
        delete = Adw.ActionRow(title="Remove this band")
        btn = Gtk.Button(icon_name="user-trash-symbolic", valign=Gtk.Align.CENTER)
        btn.add_css_class("flat")
        btn.connect("clicked", lambda _b: self._remove_band(band))
        delete.add_suffix(btn)
        row.add_row(delete)
        return row

    def _band_set(self, band: EqBand, attr: str, value) -> None:
        setattr(band, attr, value)
        self.curve.queue_draw()
        self._sync_bands()

    def _band_edit(self, fn) -> None:
        if self._loading:
            return
        fn()
        self.curve.queue_draw()
        self.ctl.changed()

    def _sync_bands(self) -> None:
        self._loading = True
        try:
            for sync in self._band_syncs:
                sync()
        finally:
            self._loading = False

    # ---- curve callbacks ----------------------------------------------------------

    def _curve_changed(self) -> None:
        self._sync_bands()
        self.ctl.changed()

    def _curve_selected(self, index: int | None) -> None:
        for i, row in enumerate(self._band_rows):
            if index is not None and i == index and self.bands():
                row.set_expanded(True)

    def _add_band(self, freq: float, gain: float) -> None:
        if len(self.bands()) >= MAX_BANDS:
            self.get_root().toast(f"Up to {MAX_BANDS} bands per EQ")
            return
        self.bands().append(EqBand(kind="peaking", freq=round(freq), q=1.0, gain_db=gain))
        self._rebuild()
        self.curve.select(len(self.bands()) - 1)
        self.ctl.changed()

    def _remove_band(self, band: EqBand) -> None:
        self.bands().remove(band)
        self.curve.select(None)
        self._rebuild()
        self.ctl.changed()

    def _reset(self) -> None:
        self.bands().clear()
        self.curve.select(None)
        self._rebuild()
        self.ctl.changed()

    def _auto_headroom(self) -> None:
        self.profile.preamp_db = suggested_preamp_db(self.profile)
        self.ctl.changed()
        self.get_root().toast(f"Preamp set to {self.profile.preamp_db:+.1f} dB")
