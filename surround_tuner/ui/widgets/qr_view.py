"""Draws a QR code: black on white in both themes, so phones can read it."""

from __future__ import annotations

from gi.repository import Gtk

from ...remote import qr

QUIET = 4


class QrView(Gtk.DrawingArea):
    def __init__(self, size: int = 240) -> None:
        super().__init__(content_width=size, content_height=size, halign=Gtk.Align.CENTER)
        self._grid: list[list[bool]] = []
        self.add_css_class("qr")
        self.set_overflow(Gtk.Overflow.HIDDEN)
        self.set_draw_func(self._draw)
        self.update_property([Gtk.AccessibleProperty.LABEL], ["QR code for pairing a phone"])

    def set_text(self, text: str) -> None:
        self._grid = qr.encode(text) if text else []
        self.queue_draw()

    def _draw(self, _area, cr, width, height) -> None:
        cr.set_source_rgb(1, 1, 1)
        cr.paint()
        if not self._grid:
            return
        count = len(self._grid) + 2 * QUIET
        # Whole pixels keep the edges sharp.
        step = max(1, min(width, height) // count)
        x0 = (width - step * len(self._grid)) // 2
        y0 = (height - step * len(self._grid)) // 2
        cr.set_source_rgb(0.05, 0.05, 0.1)
        for r, row in enumerate(self._grid):
            for c, dark in enumerate(row):
                if dark:
                    cr.rectangle(x0 + c * step, y0 + r * step, step, step)
        cr.fill()
