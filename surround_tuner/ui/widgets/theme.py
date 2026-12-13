"""Colours for the custom-drawn widgets, following light/dark mode."""

from __future__ import annotations

from gi.repository import Adw

ACCENT = (0.21, 0.52, 0.89)
ACCENT_2 = (0.57, 0.38, 0.95)
WARM = (0.96, 0.47, 0.24)
GREEN = (0.18, 0.76, 0.49)

BAND_COLOURS = [
    (0.21, 0.52, 0.89), (0.57, 0.38, 0.95), (0.96, 0.47, 0.24), (0.18, 0.76, 0.49),
    (0.93, 0.33, 0.55), (0.96, 0.76, 0.18), (0.20, 0.74, 0.82), (0.62, 0.62, 0.66),
]


def dark() -> bool:
    return Adw.StyleManager.get_default().get_dark()


def fg(alpha: float = 1.0) -> tuple[float, float, float, float]:
    return (1, 1, 1, alpha) if dark() else (0, 0, 0, alpha * 0.85)


def surface() -> tuple[float, float, float]:
    return (0.13, 0.13, 0.16) if dark() else (0.97, 0.97, 0.99)


def rounded_rect(cr, x: float, y: float, w: float, h: float, r: float) -> None:
    import math

    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    cr.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
    cr.close_path()
