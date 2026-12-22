"""Before and after levels of typical sounds, for the Sound modes page."""

from __future__ import annotations

from typing import Callable

from gi.repository import Gtk

from ...dsp.dynamics import EXAMPLES, example_levels
from ...model import Profile
from . import theme

DB_MIN, DB_MAX = -64.0, 0.0
PAD_X, PAD_T, PAD_B = 20, 44, 34
BAR_W = 52


class LoudnessView(Gtk.DrawingArea):
    def __init__(self, get_profile: Callable[[], Profile]) -> None:
        super().__init__()
        self.get_profile = get_profile
        self.set_content_height(230)
        self.set_hexpand(True)
        self.set_draw_func(self._draw)

    def _levels(self) -> list[float]:
        p = self.get_profile()
        return example_levels(
            p.night.strength if p.night.enabled else None,
            p.dialogue.amount if p.dialogue.enabled else 0.0,
            p.footsteps.amount if p.footsteps.enabled else 0.0,
        )

    def _draw(self, area, cr, w, h) -> None:
        theme.rounded_rect(cr, 0.5, 0.5, w - 1, h - 1, 14)
        cr.set_source_rgb(*theme.surface())
        cr.fill()
        cr.select_font_face("Sans")

        base, span = h - PAD_B, h - PAD_B - PAD_T

        def height(db: float) -> float:
            return max(4.0, span * (min(DB_MAX, max(DB_MIN, db)) - DB_MIN) / (DB_MAX - DB_MIN))

        # Legend.
        cr.set_font_size(11)
        x = PAD_X
        for colour, label in ((theme.fg(0.16), "Original"), ((*theme.ACCENT, 1), "What you hear")):
            theme.rounded_rect(cr, x, 15, 10, 10, 3)
            cr.set_source_rgba(*colour)
            cr.fill()
            cr.set_source_rgba(*theme.fg(0.65))
            cr.move_to(x + 16, 24)
            cr.show_text(label)
            x += 16 + cr.text_extents(label).x_advance + 18

        slot = (w - 2 * PAD_X) / len(EXAMPLES)
        bar = min(BAR_W, slot * 0.5)
        for i, ((name, before, _centre), after) in enumerate(zip(EXAMPLES, self._levels())):
            cx = PAD_X + slot * (i + 0.5)
            hb, ha = height(before), height(after)
            # The original as a wider, soft bar behind.
            theme.rounded_rect(cr, cx - bar / 2 - 6, base - hb, bar + 12, hb, min(10, hb / 2))
            cr.set_source_rgba(*theme.fg(0.13))
            cr.fill()
            theme.rounded_rect(cr, cx - bar / 2, base - ha, bar, ha, min(8, ha / 2))
            cr.set_source_rgba(*theme.ACCENT, 0.95)
            cr.fill()

            change = round(after - before)
            if change:
                text = f"{change:+d} dB".replace("-", "−")
                cr.set_font_size(11)
                cr.select_font_face("Sans", 0, 1)
                ext = cr.text_extents(text)
                cr.set_source_rgba(*theme.fg(0.8))
                cr.move_to(cx - ext.x_advance / 2, base - max(ha, hb) - 7)
                cr.show_text(text)
                cr.select_font_face("Sans", 0, 0)
            cr.set_font_size(12)
            ext = cr.text_extents(name)
            cr.set_source_rgba(*theme.fg(0.7))
            cr.move_to(cx - ext.x_advance / 2, h - 13)
            cr.show_text(name)
