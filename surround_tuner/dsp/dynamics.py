"""Night mode's level curve, for drawing. The same maths runs in
``plugin/surround_tuner_dsp.c`` (``night_curve``); a test compares the two."""

from __future__ import annotations

import numpy as np

PIVOT_DB = -26.0  # stays as it is; louder goes down, quieter comes up
KNEE_DB = 5.0


def _smoothstep(lo: float, hi: float, x: np.ndarray) -> np.ndarray:
    t = np.clip((x - lo) / (hi - lo), 0, 1)
    return t * t * (3 - 2 * t)


def night_gain_db(level_db, strength: float) -> np.ndarray:
    """Gain night mode applies to sound at ``level_db`` (dBFS, RMS)."""
    level = np.asarray(level_db, dtype=float)
    s = min(1.0, max(0.0, strength))
    over = level - PIVOT_DB
    down, up, most = 0.35 + 0.45 * s, 0.2 + 0.35 * s, 4 + 8 * s
    t = (over + KNEE_DB) / (2 * KNEE_DB)
    knee = KNEE_DB * up * (1 - t) ** 2 - KNEE_DB * down * t**2
    g = np.where(over >= KNEE_DB, -over * down, np.where(over <= -KNEE_DB, -over * up, knee))
    g = np.minimum(g, most)
    return np.where(g > 0, g * _smoothstep(-72, -54, level), g)


# Typical sounds and their levels: (name, dBFS RMS, plays in the centre).
EXAMPLES = (
    ("Explosion", -9.0, False),
    ("Music", -20.0, False),
    ("Voices", -29.0, True),
    ("Whisper", -44.0, True),
    ("Footsteps", -52.0, False),
)


def example_levels(night: float | None, dialogue: float, footsteps: float) -> list[float]:
    """Roughly where the example sounds end up. ``night`` is the strength, or
    ``None`` when night mode is off; the other two are 0 when off."""
    out = []
    for name, level, centre in EXAMPLES:
        if name == "Footsteps":
            level += 11 * footsteps
        elif name == "Explosion":
            level -= 5 * footsteps
        if centre:
            level += 6 * dialogue
        if night is not None:
            level += float(night_gain_db(level, night))
        out.append(level)
    return out
