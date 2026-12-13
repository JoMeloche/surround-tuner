"""Test signals."""

from __future__ import annotations

import numpy as np


def pink_noise(seconds: float, rate: int, seed: int = 7, level_db: float = -20.0) -> np.ndarray:
    """Band-limited pink noise (-3 dB/octave) at an RMS level in dBFS, with
    short fades so it starts and stops without clicks."""
    n = int(seconds * rate)
    rng = np.random.default_rng(seed)
    spectrum = np.fft.rfft(rng.standard_normal(n))
    freqs = np.fft.rfftfreq(n, 1.0 / rate)
    shape = np.zeros_like(freqs)
    band = (freqs >= 40) & (freqs <= 16000)
    shape[band] = 1.0 / np.sqrt(freqs[band])
    noise = np.fft.irfft(spectrum * shape, n)
    noise *= 10 ** (level_db / 20) / np.sqrt(np.mean(noise**2))
    fade = int(0.02 * rate)
    ramp = np.linspace(0.0, 1.0, fade)
    noise[:fade] *= ramp
    noise[-fade:] *= ramp[::-1]
    return noise.astype(np.float32)
