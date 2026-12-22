"""Vertical level meters, one per speaker."""

from __future__ import annotations

import cairo
from gi.repository import Gtk

from ...engine.meters import FLOOR_DB, Ballistics
from . import theme

RANGE_DB = 70.0
AMBER = (0.96, 0.72, 0.18)
RED = (0.90, 0.24, 0.24)
SCALE = (0, -10, -20, -30, -40, -50, -60)
# Left to right and front to back, the way the speakers stand in the room.
ORDER = ("FL", "FC", "FR", "SL", "SR", "RL", "RR", "LFE")
GAP_BEFORE = {"SL", "RL", "LFE"}


def fraction(db: float) -> float:
    return min(1.0, max(0.0, 1 + db / RANGE_DB))


class MeterBars(Gtk.DrawingArea):
    """``compact`` leaves out the scale and the numbers."""

    def __init__(self, height: int = 280, compact: bool = False) -> None:
        super().__init__(accessible_role=Gtk.AccessibleRole.IMG)
        self.compact = compact
        self.levels = Ballistics()
        self.channels: tuple[str, ...] = ORDER
        self.off: set[str] = set()
        self.clipped: set[str] = set()
        self.names: dict[str, str] = {}
        self.set_content_height(height)
        self.set_hexpand(True)
        self.set_draw_func(self._draw)
        self.update_property([Gtk.AccessibleProperty.LABEL], ["Live level of each speaker"])

    def show_channels(self, channels: tuple[str, ...], names: dict[str, str] | None = None) -> None:
        self.channels = tuple(c for c in ORDER if c in channels)
        self.names = names or {}

    # ---- drawing ------------------------------------------------------------

    def _columns(self, x0: float, width: float) -> tuple[dict[str, float], float]:
        """Centre x of each meter, and the width of a slot. Groups (front,
        sides, rears, subwoofer) stand slightly apart."""
        gaps = sum(1 for c in self.channels[1:] if c in GAP_BEFORE)
        slot = min(120.0, width / (len(self.channels) + gaps * 0.35))
        total = slot * (len(self.channels) + gaps * 0.35)
        x = x0 + (width - total) / 2
        out = {}
        for i, ch in enumerate(self.channels):
            if i and ch in GAP_BEFORE:
                x += slot * 0.35
            out[ch] = x + slot / 2
            x += slot
        return out, slot

    @staticmethod
    def _text(cr, x: float, y: float, text: str, size: float, colour, bold: bool = False) -> None:
        cr.select_font_face("Sans", 0, 1 if bold else 0)
        cr.set_font_size(size)
        ext = cr.text_extents(text)
        cr.set_source_rgba(*colour)
        cr.move_to(x - ext.width / 2 - ext.x_bearing, y)
        cr.show_text(text)

    def _draw(self, area, cr, w, h) -> None:
        theme.rounded_rect(cr, 0.5, 0.5, w - 1, h - 1, 16)
        cr.set_source_rgb(*theme.surface())
        cr.fill()

        pad = 16
        left = pad if self.compact else 48
        top = 16 if self.compact else 24
        bottom = h - (32 if self.compact else 54)
        height = bottom - top
        columns, slot = self._columns(left, w - left - pad)
        width = min(30.0, slot * 0.52)

        if not self.compact:
            for db in SCALE:
                y = round(bottom - fraction(db) * height) + 0.5
                cr.set_source_rgba(*theme.fg(0.08))
                cr.set_line_width(1)
                cr.move_to(left, y)
                cr.line_to(w - pad, y)
                cr.stroke()
                self._text(cr, 28, y + 3.5, str(db), 10, theme.fg(0.5))

        for ch, x in columns.items():
            self._meter(cr, ch, x - width / 2, top, width, height)
            off = ch in self.off
            playing = self.levels[ch].playing and not off
            self._text(cr, x, bottom + 18, self.names.get(ch, ch), 12,
                       theme.fg(1.0 if playing else 0.45), bold=True)
            if not self.compact:
                self._text(cr, x, bottom + 36, self._value(ch), 10.5,
                           (*RED, 1) if ch in self.clipped else theme.fg(0.6 if playing else 0.4))

    def _value(self, ch: str) -> str:
        if ch in self.off:
            return "off"
        if ch in self.clipped:
            return "too loud"
        hold = self.levels[ch].hold
        return f"{min(hold, 0.0):.0f} dB".replace("-0 ", "0 ") if hold > -RANGE_DB else "silent"

    def _meter(self, cr, ch: str, x: float, top: float, width: float, height: float) -> None:
        radius = min(6.0, width / 2)
        bottom = top + height
        theme.rounded_rect(cr, x, top, width, height, radius)
        cr.set_source_rgba(*theme.fg(0.04 if ch in self.off else 0.09))
        cr.fill()

        c = self.levels[ch]
        base = theme.WARM if ch == "LFE" else theme.ACCENT
        cr.save()
        theme.rounded_rect(cr, x, top, width, height, radius)
        cr.clip()
        if c.level > -RANGE_DB:
            y = bottom - fraction(c.level) * height
            grad = cairo.LinearGradient(0, bottom, 0, top)
            grad.add_color_stop_rgba(0, *base, 0.55)
            grad.add_color_stop_rgba(fraction(-12), *base, 1)
            grad.add_color_stop_rgba(fraction(-5), *AMBER, 1)
            grad.add_color_stop_rgba(1, *RED, 1)
            cr.set_source(grad)
            cr.rectangle(x, y, width, bottom - y)
            cr.fill()
        if c.hold > -RANGE_DB and c.hold > FLOOR_DB:
            y = max(top, bottom - fraction(c.hold) * height)
            cr.set_source_rgba(*theme.fg(0.75))
            cr.rectangle(x, y, width, 2)
            cr.fill()
        cr.restore()
        if ch in self.clipped:
            theme.rounded_rect(cr, x - 2, top - 2, width + 4, height + 4, radius + 2)
            cr.set_source_rgba(*RED, 1)
            cr.set_line_width(2)
            cr.stroke()
