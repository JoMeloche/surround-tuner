"""Biquad filter design and frequency response.

The coefficient formulas follow the RBJ "Audio EQ Cookbook". Shelf filters use
a fixed slope of S = 1, which is what PipeWire's builtin ``bq_lowshelf`` and
``bq_highshelf`` do, so the curves drawn in the UI match what you hear.

Low-pass and high-pass sections are always emitted as ``bq_raw`` nodes with
coefficients computed here, because PipeWire's builtin ``bq_lowpass`` and
``bq_highpass`` interpret ``Q`` as a resonance in dB (it comes from WebAudio),
which makes a proper Linkwitz-Riley crossover impossible to express directly.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

# Sample rates we pre-compute coefficients for when emitting bq_raw nodes.
COMMON_RATES = (44100, 48000, 88200, 96000, 176400, 192000)

BUTTERWORTH_Q = 1.0 / math.sqrt(2.0)


@dataclass(frozen=True)
class Coefficients:
    b0: float
    b1: float
    b2: float
    a0: float
    a1: float
    a2: float

    def normalized(self) -> "Coefficients":
        a0 = self.a0
        return Coefficients(self.b0 / a0, self.b1 / a0, self.b2 / a0, 1.0, self.a1 / a0, self.a2 / a0)

    def as_dict(self) -> dict[str, float]:
        n = self.normalized()
        return {"b0": n.b0, "b1": n.b1, "b2": n.b2, "a0": 1.0, "a1": n.a1, "a2": n.a2}


IDENTITY = Coefficients(1.0, 0.0, 0.0, 1.0, 0.0, 0.0)


def _w0(freq: float, rate: float) -> float | None:
    if freq <= 0 or freq >= rate / 2:
        return None
    return 2.0 * math.pi * freq / rate


def peaking(freq: float, q: float, gain_db: float, rate: float) -> Coefficients:
    w0 = _w0(freq, rate)
    if w0 is None or q <= 0:
        return IDENTITY
    a = 10 ** (gain_db / 40)
    alpha = math.sin(w0) / (2 * q)
    k = math.cos(w0)
    return Coefficients(1 + alpha * a, -2 * k, 1 - alpha * a, 1 + alpha / a, -2 * k, 1 - alpha / a)


def lowshelf(freq: float, gain_db: float, rate: float) -> Coefficients:
    w0 = _w0(freq, rate)
    if w0 is None:
        return IDENTITY
    a = 10 ** (gain_db / 40)
    alpha = math.sin(w0) / 2 * math.sqrt(2)  # S = 1
    k = math.cos(w0)
    k2 = 2 * math.sqrt(a) * alpha
    return Coefficients(
        a * ((a + 1) - (a - 1) * k + k2),
        2 * a * ((a - 1) - (a + 1) * k),
        a * ((a + 1) - (a - 1) * k - k2),
        (a + 1) + (a - 1) * k + k2,
        -2 * ((a - 1) + (a + 1) * k),
        (a + 1) + (a - 1) * k - k2,
    )


def highshelf(freq: float, gain_db: float, rate: float) -> Coefficients:
    w0 = _w0(freq, rate)
    if w0 is None:
        return IDENTITY
    a = 10 ** (gain_db / 40)
    alpha = math.sin(w0) / 2 * math.sqrt(2)  # S = 1
    k = math.cos(w0)
    k2 = 2 * math.sqrt(a) * alpha
    return Coefficients(
        a * ((a + 1) + (a - 1) * k + k2),
        -2 * a * ((a - 1) + (a + 1) * k),
        a * ((a + 1) + (a - 1) * k - k2),
        (a + 1) - (a - 1) * k + k2,
        2 * ((a - 1) - (a + 1) * k),
        (a + 1) - (a - 1) * k - k2,
    )


def lowpass(freq: float, q: float, rate: float) -> Coefficients:
    w0 = _w0(freq, rate)
    if w0 is None:
        return IDENTITY
    alpha = math.sin(w0) / (2 * q)
    k = math.cos(w0)
    return Coefficients((1 - k) / 2, 1 - k, (1 - k) / 2, 1 + alpha, -2 * k, 1 - alpha)


def highpass(freq: float, q: float, rate: float) -> Coefficients:
    w0 = _w0(freq, rate)
    if w0 is None:
        return IDENTITY
    alpha = math.sin(w0) / (2 * q)
    k = math.cos(w0)
    return Coefficients((1 + k) / 2, -(1 + k), (1 + k) / 2, 1 + alpha, -2 * k, 1 - alpha)


def one_pole(hz: float, rate: float) -> Coefficients:
    """A first-order average, for smoothing control signals. A second-order
    biquad this slow would lose its accuracy in single precision."""
    a = 1.0 - math.exp(-2 * math.pi * hz / rate)
    return Coefficients(a, 0.0, 0.0, 1.0, a - 1.0, 0.0)


def raw_config(design_at) -> dict:
    """Config of a ``bq_raw`` node; ``design_at(rate)`` returns the coefficients."""
    return {"coefficients": [{"rate": rate, **design_at(rate).as_dict()} for rate in COMMON_RATES]}


def notch(freq: float, q: float, rate: float) -> Coefficients:
    w0 = _w0(freq, rate)
    if w0 is None or q <= 0:
        return IDENTITY
    alpha = math.sin(w0) / (2 * q)
    k = math.cos(w0)
    return Coefficients(1, -2 * k, 1, 1 + alpha, -2 * k, 1 - alpha)


def design(kind: str, freq: float, q: float, gain_db: float, rate: float) -> Coefficients:
    """Design one biquad section by EQ band kind name."""
    if kind == "peaking":
        return peaking(freq, q, gain_db, rate)
    if kind == "lowshelf":
        return lowshelf(freq, gain_db, rate)
    if kind == "highshelf":
        return highshelf(freq, gain_db, rate)
    if kind == "lowpass":
        return lowpass(freq, q, rate)
    if kind == "highpass":
        return highpass(freq, q, rate)
    if kind == "notch":
        return notch(freq, q, rate)
    raise ValueError(f"unknown filter kind: {kind}")


def response_db(coeffs: Coefficients, freqs: np.ndarray, rate: float) -> np.ndarray:
    """Magnitude response in dB of one biquad at the given frequencies."""
    w = 2 * np.pi * np.asarray(freqs, dtype=float) / rate
    z1 = np.exp(-1j * w)
    z2 = z1 * z1
    num = coeffs.b0 + coeffs.b1 * z1 + coeffs.b2 * z2
    den = coeffs.a0 + coeffs.a1 * z1 + coeffs.a2 * z2
    mag = np.abs(num / den)
    return 20 * np.log10(np.maximum(mag, 1e-12))


def log_frequencies(n: int = 256, lo: float = 20.0, hi: float = 20000.0) -> np.ndarray:
    return np.geomspace(lo, hi, n)
