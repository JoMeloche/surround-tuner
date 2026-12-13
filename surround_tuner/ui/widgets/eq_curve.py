"""Frequency response graph with draggable EQ band handles.

* Drag a handle to change a band's frequency and gain.
* Scroll over a handle to change its Q (width).
* Double-click empty space to add a band there.
"""

from __future__ import annotations

import math
from typing import Callable

import numpy as np
from gi.repository import Gtk

from ...dsp import biquad
from ...model import EqBand
from . import theme

F_LO, F_HI = 20.0, 20000.0
GRID_FREQS = [20, 50, 100, 200, 500, 1000, 2000, 5000, 10000, 20000]
HANDLE_R = 9.0
PAD_L, PAD_R, PAD_T, PAD_B = 40, 14, 14, 26


def _fmt_freq(f: float) -> str:
    return f"{f / 1000:g}k" if f >= 1000 else f"{f:g}"


class EqCurve(Gtk.DrawingArea):
    def __init__(self, db_range: float = 18.0, height: int = 260, db_min: float | None = None,
                 db_max: float | None = None) -> None:
        super().__init__()
        self.set_content_height(height)
        self.set_hexpand(True)
        self.add_css_class("eq-curve")
        self.db_range = db_range
        self.db_min = -db_range if db_min is None else db_min
        self.db_max = db_range if db_max is None else db_max
        self.bands: list[EqBand] = []
        self.editable = True
        # Extra curves drawn under the main one: (dB array, rgb, label).
        self.background_curves: list[tuple[np.ndarray, tuple, str]] = []
        # Labels of background curves drawn as a line only, without a fill.
        self.unfilled_labels: set[str] = set()
        self.offset_db = 0.0
        self.selected: int | None = None
        self.on_changed: Callable[[], None] | None = None
        self.on_selected: Callable[[int | None], None] | None = None
        self.on_add: Callable[[float, float], None] | None = None
        self._freqs = biquad.log_frequencies(300)
        self._drag_index: int | None = None
        self._drag_origin = (0.0, 0.0)
        self.set_draw_func(self._draw)

        drag = Gtk.GestureDrag()
        drag.connect("drag-begin", self._drag_begin)
        drag.connect("drag-update", self._drag_update)
        drag.connect("drag-end", lambda *_: setattr(self, "_drag_index", None))
        self.add_controller(drag)

        click = Gtk.GestureClick()
        click.connect("pressed", self._pressed)
        self.add_controller(click)

        scroll = Gtk.EventControllerScroll.new(Gtk.EventControllerScrollFlags.VERTICAL)
        scroll.connect("scroll", self._scroll)
        self.add_controller(scroll)

    # ---- public -------------------------------------------------------------

    def set_bands(self, bands: list[EqBand]) -> None:
        self.bands = bands
        if self.selected is not None and self.selected >= len(bands):
            self.selected = None
        self.queue_draw()

    def select(self, index: int | None) -> None:
        self.selected = index
        self.queue_draw()

    # ---- geometry -------------------------------------------------------------

    def _plot(self) -> tuple[float, float, float, float]:
        w, h = self.get_width(), self.get_height()
        return PAD_L, PAD_T, max(1, w - PAD_L - PAD_R), max(1, h - PAD_T - PAD_B)

    def _x(self, f: float) -> float:
        x0, _, pw, _ = self._plot()
        return x0 + pw * (math.log10(f) - math.log10(F_LO)) / (math.log10(F_HI) - math.log10(F_LO))

    def _y(self, db: float) -> float:
        _, y0, _, ph = self._plot()
        db = max(self.db_min, min(self.db_max, db))
        return y0 + ph * (self.db_max - db) / (self.db_max - self.db_min)

    def _f_at(self, x: float) -> float:
        x0, _, pw, _ = self._plot()
        t = (x - x0) / pw
        return 10 ** (math.log10(F_LO) + t * (math.log10(F_HI) - math.log10(F_LO)))

    def _db_at(self, y: float) -> float:
        _, y0, _, ph = self._plot()
        return self.db_max - (y - y0) / ph * (self.db_max - self.db_min)

    def _handle_pos(self, band: EqBand) -> tuple[float, float]:
        gain = band.gain_db if band.kind in ("peaking", "lowshelf", "highshelf") else 0.0
        return self._x(band.freq), self._y(gain)

    def _hit(self, x: float, y: float) -> int | None:
        best, best_d = None, HANDLE_R * 2.2
        for i, band in enumerate(self.bands):
            hx, hy = self._handle_pos(band)
            d = math.hypot(hx - x, hy - y)
            if d < best_d:
                best, best_d = i, d
        return best

    # ---- input --------------------------------------------------------------

    def _pressed(self, gesture, n_press, x, y) -> None:
        if not self.editable:
            return
        hit = self._hit(x, y)
        if n_press == 2 and hit is None and self.on_add:
            self.on_add(self._f_at(x), round(self._db_at(y) * 2) / 2)
            return
        self.selected = hit
        if self.on_selected:
            self.on_selected(hit)
        self.queue_draw()

    def _drag_begin(self, gesture, x, y) -> None:
        if not self.editable:
            return
        self._drag_index = self._hit(x, y)
        self._drag_origin = (x, y)

    def _drag_update(self, gesture, dx, dy) -> None:
        if self._drag_index is None:
            return
        band = self.bands[self._drag_index]
        x0, y0 = self._drag_origin
        band.freq = float(round(min(F_HI, max(F_LO, self._f_at(x0 + dx)))))
        if band.kind in ("peaking", "lowshelf", "highshelf"):
            band.gain_db = round(max(self.db_min, min(self.db_max, self._db_at(y0 + dy))) * 10) / 10
        self.selected = self._drag_index
        self.queue_draw()
        if self.on_changed:
            self.on_changed()

    def _scroll(self, ctrl, dx, dy) -> bool:
        if not self.editable or self.selected is None:
            return False
        band = self.bands[self.selected]
        band.q = round(min(10.0, max(0.1, band.q * (0.9 if dy > 0 else 1.1))), 2)
        self.queue_draw()
        if self.on_changed:
            self.on_changed()
        return True

    # ---- drawing ------------------------------------------------------------

    def _curve_path(self, cr, ydb: np.ndarray) -> None:
        for i, (f, db) in enumerate(zip(self._freqs, ydb)):
            x, y = self._x(f), self._y(db)
            if i == 0:
                cr.move_to(x, y)
            else:
                cr.line_to(x, y)

    def _draw(self, area, cr, w, h) -> None:
        x0, y0, pw, ph = self._plot()
        theme.rounded_rect(cr, 0.5, 0.5, w - 1, h - 1, 14)
        cr.set_source_rgb(*theme.surface())
        cr.fill()

        cr.set_line_width(1)
        cr.select_font_face("Sans")
        cr.set_font_size(10)
        for f in GRID_FREQS:
            x = self._x(f)
            cr.set_source_rgba(*theme.fg(0.08))
            cr.move_to(x, y0)
            cr.line_to(x, y0 + ph)
            cr.stroke()
            cr.set_source_rgba(*theme.fg(0.45))
            label = _fmt_freq(f)
            ext = cr.text_extents(label)
            cr.move_to(min(max(x - ext.width / 2, x0), x0 + pw - ext.width), h - 8)
            cr.show_text(label)
        step = 6 if self.db_max - self.db_min >= 24 else 3
        db = int(math.ceil(self.db_min / step)) * step
        while db <= self.db_max:
            y = self._y(db)
            cr.set_source_rgba(*theme.fg(0.2 if db == 0 else 0.08))
            cr.move_to(x0, y)
            cr.line_to(x0 + pw, y)
            cr.stroke()
            cr.set_source_rgba(*theme.fg(0.45))
            label = f"{db:+d}" if db else "0"
            ext = cr.text_extents(label)
            cr.move_to(x0 - ext.width - 8, y + ext.height / 2)
            cr.show_text(label)
            db += step

        legend_x = x0 + 12
        for ydb, rgb, label in self.background_curves:
            if label not in self.unfilled_labels:
                self._curve_path(cr, ydb)
                cr.line_to(x0 + pw, y0 + ph)
                cr.line_to(x0, y0 + ph)
                cr.close_path()
                cr.set_source_rgba(*rgb, 0.10)
                cr.fill()
            cr.set_source_rgba(*rgb, 0.95)
            cr.set_line_width(2.5)
            self._curve_path(cr, ydb)
            cr.stroke()
            if label:
                cr.set_font_size(11)
                cr.arc(legend_x + 4, y0 + 14, 4, 0, 2 * math.pi)
                cr.fill()
                cr.set_source_rgba(*theme.fg(0.75))
                cr.move_to(legend_x + 13, y0 + 18)
                cr.show_text(label)
                legend_x += 26 + cr.text_extents(label).x_advance

        if self.bands or not self.background_curves:
            total = np.full(len(self._freqs), self.offset_db)
            for i, band in enumerate(self.bands):
                if not band.enabled:
                    continue
                c = biquad.design(band.kind, band.freq, band.q, band.gain_db, 48000)
                resp = biquad.response_db(c, self._freqs, 48000)
                total += resp
                if i == self.selected:
                    cr.set_source_rgba(*theme.BAND_COLOURS[i % len(theme.BAND_COLOURS)], 0.18)
                    self._curve_path(cr, resp)
                    cr.line_to(x0 + pw, self._y(0))
                    cr.line_to(x0, self._y(0))
                    cr.close_path()
                    cr.fill()

            # Filled main curve with a soft gradient.
            import cairo

            grad = cairo.LinearGradient(0, y0, 0, y0 + ph)
            grad.add_color_stop_rgba(0, *theme.ACCENT, 0.35)
            grad.add_color_stop_rgba(1, *theme.ACCENT_2, 0.02)
            self._curve_path(cr, total)
            cr.line_to(x0 + pw, self._y(self.db_min))
            cr.line_to(x0, self._y(self.db_min))
            cr.close_path()
            cr.set_source(grad)
            cr.fill()
            cr.set_source_rgb(*theme.ACCENT)
            cr.set_line_width(2.5)
            self._curve_path(cr, total)
            cr.stroke()

        if self.editable:
            cr.set_font_size(10)
            for i, band in enumerate(self.bands):
                hx, hy = self._handle_pos(band)
                rgb = theme.BAND_COLOURS[i % len(theme.BAND_COLOURS)]
                alpha = 1.0 if band.enabled else 0.35
                if i == self.selected:
                    cr.set_source_rgba(*rgb, 0.25)
                    cr.arc(hx, hy, HANDLE_R + 6, 0, 2 * math.pi)
                    cr.fill()
                cr.set_source_rgba(*rgb, alpha)
                cr.arc(hx, hy, HANDLE_R, 0, 2 * math.pi)
                cr.fill()
                cr.set_source_rgba(1, 1, 1, alpha)
                label = str(i + 1)
                ext = cr.text_extents(label)
                cr.move_to(hx - ext.width / 2 - ext.x_bearing, hy + ext.height / 2)
                cr.show_text(label)
