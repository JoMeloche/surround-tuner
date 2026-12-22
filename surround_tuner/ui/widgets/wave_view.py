"""The microphone test: two waveforms, before and after cleaning."""

from __future__ import annotations

import math

import numpy as np
from gi.repository import Gtk

from ...dsp.voice import envelope

BAR, GAP = 3.0, 2.0
FLOOR_DB = -60.0


class WaveView(Gtk.DrawingArea):
    """One recording as rounded bars on a dB scale, so quiet background noise
    is visible next to a voice."""

    def __init__(self, colour: tuple[float, float, float], height: int = 64) -> None:
        super().__init__(hexpand=True)
        self.colour = colour
        self.samples = np.zeros(0)
        self.progress: float | None = None  # playback position, 0 to 1
        self._bars: tuple[int, np.ndarray] | None = None
        self.set_content_height(height)
        self.set_draw_func(self._draw)

    def set_samples(self, samples: np.ndarray) -> None:
        self.samples = samples
        self.progress = None
        self._bars = None
        self.queue_draw()

    def set_progress(self, progress: float | None) -> None:
        self.progress = progress
        self.queue_draw()

    def _draw(self, area, cr, w, h) -> None:
        count = max(1, int(w // (BAR + GAP)))
        if self._bars is None or self._bars[0] != count:
            peaks = envelope(self.samples, count)
            level = 20 * np.log10(np.maximum(peaks, 1e-6))
            self._bars = (count, np.clip(1 - level / FLOOR_DB, 0, 1))
        cr.set_line_width(BAR)
        cr.set_line_cap(1)  # round
        for i, value in enumerate(self._bars[1]):
            x = i * (BAR + GAP) + BAR / 2
            half = max(0.01, value * (h / 2 - BAR))
            played = self.progress is None or i / count <= self.progress
            cr.set_source_rgba(*self.colour, 1.0 if played else 0.3)
            cr.move_to(x, math.floor(h / 2) - half)
            cr.line_to(x, math.floor(h / 2) + half)
            cr.stroke()
