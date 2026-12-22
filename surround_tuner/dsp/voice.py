"""Small measurements on a microphone recording, for the before/after test."""

from __future__ import annotations

import numpy as np

FRAME_S = 0.02
SILENCE_DB = -90.0


def envelope(samples: np.ndarray, points: int) -> np.ndarray:
    """Peak level per slice, for drawing a waveform with ``points`` bars."""
    if len(samples) == 0 or points < 1:
        return np.zeros(max(0, points))
    edges = np.linspace(0, len(samples), points + 1).astype(int)
    x = np.abs(samples)
    return np.array([x[a:b].max() if b > a else 0.0 for a, b in zip(edges[:-1], edges[1:])])


def noise_floor_db(samples: np.ndarray, rate: int) -> float:
    """Level of the background: the quietest fifth of the recording, which is
    the pauses between words. In dBFS, at least ``SILENCE_DB``."""
    # Skip the start, where the microphone and the echo canceller settle.
    samples = samples[int(rate * 0.5):]
    n = int(rate * FRAME_S)
    count = len(samples) // n
    if count < 5:
        return SILENCE_DB
    power = np.mean(samples[: count * n].reshape(count, n) ** 2, axis=1)
    quiet = np.sort(power)[: max(1, count // 5)]
    return max(SILENCE_DB, float(10 * np.log10(np.mean(quiet) + 1e-12)))
