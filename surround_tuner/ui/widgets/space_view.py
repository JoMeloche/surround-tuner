"""A small 3D view of the room for the Virtual 3D page.

The 7.1 speakers stand on the floor around the listener, and the four
virtual height speakers float above the front and rear pairs that play them.
Their glow follows the Height amount, the front arc follows Width, and the
front stage rises with Lift, so the drawing shows what the sliders do.
"""

from __future__ import annotations

import math
from typing import Callable

from gi.repository import Gtk

from ...model import CHANNEL_AZIMUTH, Profile
from . import theme

FLOOR_SPEAKERS = ("FL", "FR", "FC", "SL", "SR", "RL", "RR")
HEIGHTS = (("FL", 45.0), ("FR", -45.0), ("RL", 135.0), ("RR", -135.0))
RING = 1.0


def _vec_sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _norm(a):
    n = math.sqrt(_dot(a, a)) or 1.0
    return (a[0] / n, a[1] / n, a[2] / n)


class Camera:
    """Pinhole camera behind and above the listener, looking at the room."""

    def __init__(self, w: float, h: float) -> None:
        self.eye = (0.95, -2.7, 1.9)
        target = (0.0, 0.15, 0.45)
        self.fwd = _norm(_vec_sub(target, self.eye))
        self.right = _norm(_cross(self.fwd, (0.0, 0.0, 1.0)))
        self.up = _cross(self.right, self.fwd)
        self.cx, self.cy = w / 2, h / 2 + 10
        self.f = min(w * 0.75, h * 1.0)

    def project(self, p: tuple[float, float, float]) -> tuple[float, float, float]:
        """Screen x, y and a scale factor (nearer is bigger)."""
        d = _vec_sub(p, self.eye)
        z = max(0.1, _dot(d, self.fwd))
        x = _dot(d, self.right) / z
        y = _dot(d, self.up) / z
        return self.cx + x * self.f, self.cy - y * self.f, 3.4 / z


def _floor_pos(az_deg: float, r: float = RING) -> tuple[float, float, float]:
    a = math.radians(az_deg)
    # Positive azimuth is to the left; x grows to the right.
    return (-r * math.sin(a), r * math.cos(a), 0.0)


class SpaceView(Gtk.DrawingArea):
    def __init__(self, get_profile: Callable[[], Profile], height: int = 340) -> None:
        super().__init__()
        self.get_profile = get_profile
        self.set_content_height(height)
        self.set_hexpand(True)
        self.set_draw_func(self._draw)

    # ---- drawing ------------------------------------------------------------

    def _draw(self, area, cr, w, h) -> None:
        p = self.get_profile()
        v = p.virtual3d
        on = v.enabled and p.enabled
        cam = Camera(w, h)

        theme.rounded_rect(cr, 0.5, 0.5, w - 1, h - 1, 16)
        cr.set_source_rgb(*theme.surface())
        cr.fill()

        self._draw_floor(cr, cam)
        self._draw_screen(cr, cam, v.lift if on else 0.0)

        width = v.width if on and p.mode != "headphones" else 0.0
        if width > 0:
            self._draw_width(cr, cam, width)

        # Listener.
        hx, hy, hs = cam.project((0.0, 0.0, 0.0))
        cr.set_source_rgba(*theme.ACCENT_2, 0.22)
        cr.arc(hx, hy, 20 * hs, 0, 2 * math.pi)
        cr.fill()
        head = cam.project((0.0, 0.0, 0.32))
        cr.set_source_rgba(*theme.ACCENT_2, 0.9)
        cr.arc(head[0], head[1], 9 * head[2], 0, 2 * math.pi)
        cr.fill()

        # Floor speakers, back to front so nearer ones overlap farther ones.
        order = sorted(FLOOR_SPEAKERS, key=lambda c: -math.cos(math.radians(CHANNEL_AZIMUTH[c])))
        order.reverse()
        for ch in order:
            spk = p.speakers[ch]
            x, y, s = cam.project(_floor_pos(CHANNEL_AZIMUTH[ch]))
            alpha = 1.0 if spk.enabled else 0.25
            cr.set_source_rgba(*theme.ACCENT, alpha)
            cr.arc(x, y, 15 * s, 0, 2 * math.pi)
            cr.fill()
            self._label(cr, ch, x, y, 10 * s, (1, 1, 1, alpha), bold=True)

        # Virtual height speakers.
        height = v.height if on else 0.0
        elev = math.radians(v.elevation_deg)
        for src, az in HEIGHTS:
            if not p.speakers[src].enabled:
                continue
            base = cam.project(_floor_pos(CHANNEL_AZIMUTH[src]))
            r = RING * 0.85
            top3 = (*_floor_pos(az, r)[:2], 0.25 + r * math.tan(elev))
            top = cam.project(top3)
            glow = 0.15 + 0.85 * height
            # Where it comes from: a dashed line down to the real speaker.
            cr.set_dash([4, 4])
            cr.set_line_width(1.2)
            cr.set_source_rgba(*theme.GREEN, 0.25 + 0.4 * height)
            cr.move_to(base[0], base[1])
            cr.line_to(top[0], top[1])
            cr.stroke()
            cr.set_dash([])
            if height > 0:
                # Sound arriving from above.
                cr.set_source_rgba(*theme.GREEN, 0.12 + 0.25 * height)
                cr.set_line_width(2)
                cr.move_to(top[0], top[1])
                cr.line_to(head[0], head[1])
                cr.stroke()
                for k in (2.6, 1.8):
                    cr.set_source_rgba(*theme.GREEN, 0.10 * height)
                    cr.arc(top[0], top[1], 11 * top[2] * k, 0, 2 * math.pi)
                    cr.fill()
            cr.set_source_rgba(*theme.GREEN, glow)
            cr.arc(top[0], top[1], 11 * top[2], 0, 2 * math.pi)
            cr.fill()
            self._label(cr, "T" + src, top[0], top[1], 7.5 * top[2], (1, 1, 1, 0.5 + 0.5 * glow), bold=True)

        # Caption.
        cr.set_font_size(11)
        cr.set_source_rgba(*theme.fg(0.55))
        if not p.enabled:
            text = "Processing is off"
        elif not v.enabled:
            text = "Virtual 3D is off"
        else:
            text = f"Virtual height at {v.elevation_deg:.0f}° · height {height * 100:.0f}%"
            if p.mode != "headphones":
                text += f" · width {v.width * 100:.0f}%"
        cr.move_to(16, h - 16)
        cr.show_text(text)

    def _draw_floor(self, cr, cam: Camera) -> None:
        corners = [(-1.55, -1.45, 0), (1.55, -1.45, 0), (1.55, 1.45, 0), (-1.55, 1.45, 0)]
        pts = [cam.project(c) for c in corners]
        cr.move_to(pts[0][0], pts[0][1])
        for x, y, _s in pts[1:]:
            cr.line_to(x, y)
        cr.close_path()
        cr.set_source_rgba(*theme.fg(0.035))
        cr.fill_preserve()
        cr.set_source_rgba(*theme.fg(0.08))
        cr.set_line_width(1)
        cr.stroke()
        # Back wall edges, to give the room some height.
        for x in (-1.55, 1.55):
            a = cam.project((x, 1.45, 0))
            b = cam.project((x, 1.45, 1.5))
            cr.move_to(a[0], a[1])
            cr.line_to(b[0], b[1])
        a = cam.project((-1.55, 1.45, 1.5))
        b = cam.project((1.55, 1.45, 1.5))
        cr.move_to(a[0], a[1])
        cr.line_to(b[0], b[1])
        cr.stroke()
        # Rings around the listener.
        for k in (0.5, 1.0):
            steps = 72
            for i in range(steps + 1):
                x, y, _s = cam.project(_floor_pos(i * 360 / steps, k * RING))
                (cr.move_to if i == 0 else cr.line_to)(x, y)
            cr.set_source_rgba(*theme.fg(0.07))
            cr.stroke()

    def _draw_screen(self, cr, cam: Camera, lift: float) -> None:
        y = 1.44
        tl = cam.project((-0.75, y, 0.55))
        br = cam.project((0.75, y, 1.15))
        cr.rectangle(tl[0], tl[1], br[0] - tl[0], br[1] - tl[1])
        cr.set_source_rgba(*theme.fg(0.08))
        cr.fill()
        # The front stage band: rises from the speakers toward the screen.
        z = 0.12 + 0.6 * lift
        a = cam.project((-0.55, y - 0.02, z))
        b = cam.project((0.55, y - 0.02, z))
        cr.set_line_width(4)
        cr.set_line_cap(1)
        cr.set_source_rgba(*theme.WARM, 0.35 + 0.5 * lift)
        cr.move_to(a[0], a[1])
        cr.line_to(b[0], b[1])
        cr.stroke()
        cr.set_line_cap(0)
        if lift > 0.02:
            cr.set_font_size(10)
            cr.set_source_rgba(*theme.WARM, 0.9)
            text = "Front stage lifted"
            ext = cr.text_extents(text)
            cr.move_to((a[0] + b[0]) / 2 - ext.width / 2, a[1] - 8)
            cr.show_text(text)

    def _draw_width(self, cr, cam: Camera, width: float) -> None:
        """An arc in front of the listener, spreading past FL and FR."""
        span = 30 + 32 * width
        steps = 40
        cr.set_line_width(6)
        for i in range(steps + 1):
            az = -span + 2 * span * i / steps
            x, y, _s = cam.project(_floor_pos(az, RING * 1.18))
            (cr.move_to if i == 0 else cr.line_to)(x, y)
        cr.set_source_rgba(*theme.ACCENT, 0.15 + 0.35 * width)
        cr.stroke()

    @staticmethod
    def _label(cr, text: str, x: float, y: float, size: float, rgba, bold: bool = False) -> None:
        cr.select_font_face("Sans", 0, 1 if bold else 0)
        cr.set_font_size(size)
        ext = cr.text_extents(text)
        cr.set_source_rgba(*rgba)
        cr.move_to(x - ext.width / 2 - ext.x_bearing, y + ext.height / 2)
        cr.show_text(text)
        cr.select_font_face("Sans", 0, 0)
