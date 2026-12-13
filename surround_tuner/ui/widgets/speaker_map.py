"""Top-down view of the room with the 7.1 speakers around the listener."""

from __future__ import annotations

import math
from typing import Callable

from gi.repository import Gtk

from ...model import CHANNEL_AZIMUTH, CHANNELS, Profile
from . import theme

SPK_R = 24.0


class SpeakerMap(Gtk.DrawingArea):
    def __init__(self, get_profile: Callable[[], Profile], height: int = 420) -> None:
        super().__init__()
        self.get_profile = get_profile
        self.selected = "FL"
        self.on_selected: Callable[[str], None] | None = None
        self.playing: str | None = None
        self.set_content_height(height)
        self.set_hexpand(True)
        self.set_draw_func(self._draw)
        click = Gtk.GestureClick()
        click.connect("pressed", self._pressed)
        self.add_controller(click)

    def select(self, channel: str) -> None:
        self.selected = channel
        self.queue_draw()

    # ---- geometry -----------------------------------------------------------

    def _positions(self, w: float, h: float) -> dict[str, tuple[float, float]]:
        cx, cy, r = self._centre(w, h)
        pos = {}
        for ch in CHANNELS:
            if ch == "LFE":
                pos[ch] = (cx + r * 1.15, cy - r * 0.62)
                continue
            az = math.radians(CHANNEL_AZIMUTH[ch])
            pos[ch] = (cx - r * math.sin(az) * 1.12, cy - r * math.cos(az))
        return pos

    @staticmethod
    def _centre(w: float, h: float) -> tuple[float, float, float]:
        r = min(w * 0.36, (h - 120) / 2)
        return w / 2, h / 2 + 24, r

    def _pressed(self, gesture, n, x, y) -> None:
        for ch, (px, py) in self._positions(self.get_width(), self.get_height()).items():
            if math.hypot(px - x, py - y) <= SPK_R + 6:
                self.selected = ch
                self.queue_draw()
                if self.on_selected:
                    self.on_selected(ch)
                return

    # ---- drawing ------------------------------------------------------------

    def _draw(self, area, cr, w, h) -> None:
        p = self.get_profile()
        theme.rounded_rect(cr, 0.5, 0.5, w - 1, h - 1, 16)
        cr.set_source_rgb(*theme.surface())
        cr.fill()

        cx, cy, r = self._centre(w, h)
        # Listening area rings.
        for k in (0.33, 0.66, 1.0):
            cr.set_source_rgba(*theme.fg(0.06))
            cr.set_line_width(1)
            cr.arc(cx, cy, r * k, 0, 2 * math.pi)
            cr.stroke()

        tv = p.centre.device is not None and p.mode == "speakers"
        # Screen at the front.
        sw = r * 0.9
        theme.rounded_rect(cr, cx - sw / 2, cy - r - 44, sw, 10, 4)
        cr.set_source_rgba(*(theme.ACCENT if tv else theme.fg(0.25)[:3]), 0.9 if tv else 0.25)
        cr.fill()
        cr.set_font_size(10)
        label = "TV plays centre" if tv else "Screen"
        ext = cr.text_extents(label)
        cr.set_source_rgba(*theme.fg(0.5))
        cr.move_to(cx - ext.width / 2, cy - r - 50)
        cr.show_text(label)

        # Listener.
        cr.set_source_rgba(*theme.ACCENT_2, 0.25)
        cr.arc(cx, cy, 18, 0, 2 * math.pi)
        cr.fill()
        cr.set_source_rgba(*theme.ACCENT_2, 1)
        cr.arc(cx, cy, 8, 0, 2 * math.pi)
        cr.fill()

        delays = p.channel_delays_s()
        for ch, (x, y) in self._positions(w, h).items():
            spk = p.speakers[ch]
            on = spk.enabled
            sel = ch == self.selected
            colour = theme.WARM if ch == "LFE" else theme.ACCENT
            if self.playing == ch:
                cr.set_source_rgba(*theme.GREEN, 0.35)
                cr.arc(x, y, SPK_R + 12, 0, 2 * math.pi)
                cr.fill()
            if sel:
                cr.set_source_rgba(*colour, 0.28)
                cr.arc(x, y, SPK_R + 7, 0, 2 * math.pi)
                cr.fill()
            if on and ch != "LFE":
                # Faint beam toward the listener.
                cr.set_source_rgba(*colour, 0.10 if not sel else 0.22)
                cr.set_line_width(2)
                cr.move_to(x, y)
                cr.line_to(cx, cy)
                cr.stroke()
            cr.set_source_rgba(*colour, 1.0 if on else 0.25)
            if ch == "LFE":
                theme.rounded_rect(cr, x - SPK_R, y - SPK_R * 0.8, SPK_R * 2, SPK_R * 1.6, 8)
            else:
                cr.arc(x, y, SPK_R, 0, 2 * math.pi)
            cr.fill()

            cr.set_source_rgba(1, 1, 1, 1 if on else 0.6)
            cr.set_font_size(12)
            cr.select_font_face("Sans", 0, 1)
            ext = cr.text_extents(ch)
            cr.move_to(x - ext.width / 2 - ext.x_bearing, y + ext.height / 2)
            cr.show_text(ch)
            cr.select_font_face("Sans", 0, 0)

            cr.set_font_size(10)
            if on:
                info = f"{spk.level_db:+.1f} dB · {delays[ch] * 1000:.1f} ms"
                if spk.invert:
                    info += " · ⟲"
            else:
                info = "off"
            ext = cr.text_extents(info)
            cr.set_source_rgba(*theme.fg(0.6))
            cr.move_to(x - ext.width / 2, y + SPK_R + 16)
            cr.show_text(info)
