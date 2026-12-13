"""Synthetic head-related impulse responses for headphone virtual surround.

This builds a 14-channel HRIR in the HeSuVi channel layout from a simple,
well-known spherical-head model (Brown & Duda, 1998): an interaural time
difference plus a head-shadow filter per ear, and a few early reflections and
a short diffuse tail so the sound appears outside the head.

It is not a measured HRIR, so it won't be as precise as a personal one, but it
is free to ship. Users can load any HeSuVi ``hrir.wav`` instead.
"""

from __future__ import annotations

import math
import struct
from pathlib import Path

import numpy as np

from ..model import CHANNEL_AZIMUTH

HEAD_RADIUS = 0.0875  # m
SPEED = 343.0
RATE = 48000
LENGTH = 4096

# (speaker, ear) for each of the 14 HeSuVi channels.
HESUVI_LAYOUT = [
    ("FL", "L"), ("FL", "R"), ("SL", "L"), ("SL", "R"), ("RL", "L"), ("RL", "R"),
    ("FC", "L"), ("FR", "R"), ("FR", "L"), ("SR", "R"), ("SR", "L"), ("RR", "R"),
    ("RR", "L"), ("FC", "R"),
]


def _incidence(source_az: float, ear: str) -> float:
    """Angle in radians between the source and the ear's axis (0 = facing the ear)."""
    ear_az = 90.0 if ear == "L" else -90.0
    diff = abs((source_az - ear_az + 180.0) % 360.0 - 180.0)
    return math.radians(diff)


def _shadow_filter(theta: float, rate: int) -> tuple[np.ndarray, np.ndarray]:
    """First-order head-shadow filter (bilinear transform of Brown & Duda)."""
    alpha_min, theta_min = 0.1, math.radians(150.0)
    alpha = (1 + alpha_min / 2) + (1 - alpha_min / 2) * math.cos(theta / theta_min * math.pi)
    w0 = SPEED / HEAD_RADIUS
    k = rate / w0
    b = np.array([1 + alpha * k, 1 - alpha * k])
    a = np.array([1 + k, 1 - k])
    return b / a[0], a / a[0]


def _lfilter1(b: np.ndarray, a: np.ndarray, x: np.ndarray) -> np.ndarray:
    y = np.zeros_like(x)
    x1 = y1 = 0.0
    for i, xi in enumerate(x):
        yi = b[0] * xi + b[1] * x1 - a[1] * y1
        y[i] = yi
        x1, y1 = xi, yi
    return y


def _itd(theta: float) -> float:
    """Arrival delay at one ear (seconds, relative to the head centre)."""
    if theta < math.pi / 2:
        return -HEAD_RADIUS / SPEED * math.cos(theta)
    return HEAD_RADIUS / SPEED * (theta - math.pi / 2)


def _frac_impulse(delay_samples: float, length: int, taps: int = 32) -> np.ndarray:
    """Windowed-sinc fractional delay."""
    out = np.zeros(length)
    centre = int(math.floor(delay_samples))
    n = np.arange(centre - taps // 2 + 1, centre + taps // 2 + 1)
    window = np.hanning(taps + 2)[1:-1]
    keep = (n >= 0) & (n < length)
    out[n[keep]] = (np.sinc(n - delay_samples) * window)[keep]
    return out


def _ear_response(az: float, ear: str, rate: int, length: int) -> np.ndarray:
    theta = _incidence(az, ear)
    base = 2 * HEAD_RADIUS / SPEED  # keeps every delay positive
    d = (base + _itd(theta)) * rate + 16
    b, a = _shadow_filter(theta, rate)
    h = _lfilter1(b, a, _frac_impulse(d, length))
    # Crude pinna cue: the outer ear shades high frequencies from behind,
    # which helps tell rear speakers from front ones.
    rear = max(0.0, -math.cos(math.radians(az)))
    if rear > 0:
        alpha = 1.0 - 0.6 * rear
        k = rate / (2 * math.pi * 3500.0)
        b = np.array([1 + alpha * k, 1 - alpha * k]) / (1 + k)
        a = np.array([1.0, (1 - k) / (1 + k)])
        h = _lfilter1(b, a, h)
    return h


def _room(az: float, ear: str, amount: float, rate: int, length: int, seed: int) -> np.ndarray:
    if amount <= 0:
        return np.zeros(length)
    rng = np.random.default_rng(seed)
    out = np.zeros(length)
    # A handful of early reflections arriving from around the listener.
    for i in range(8):
        delay_ms = 3.0 + i * 2.7 + rng.uniform(0, 1.5)
        refl_az = az + rng.uniform(-120, 120)
        gain = amount * 0.45 * (0.78 ** i)
        shift = int(delay_ms * rate / 1000)
        out[shift:] += gain * _ear_response(refl_az, ear, rate, length)[: length - shift]
    # Short diffuse tail: decaying noise, low-passed so it sounds natural.
    t = np.arange(length) / rate
    start = int(0.012 * rate)
    noise = rng.standard_normal(length)
    noise = _lfilter1(np.array([0.3, 0.3]), np.array([1.0, -0.4]), noise)
    env = np.exp(-t / 0.05) * (np.arange(length) > start)
    out += amount * 0.08 * noise * env
    return out


def generate(room: float = 0.35, rate: int = RATE, length: int = LENGTH) -> np.ndarray:
    """Return an array of shape (14, length) in HeSuVi channel order."""
    room = float(min(1.0, max(0.0, room)))
    chans = []
    for idx, (spk, ear) in enumerate(HESUVI_LAYOUT):
        az = CHANNEL_AZIMUTH[spk]
        h = _ear_response(az, ear, rate, length)
        h += _room(az, ear, room, rate, length, seed=1000 + idx)
        chans.append(h)
    data = np.array(chans)
    # Front centre at each ear sits around -6 dB, leaving headroom for the mix.
    fc_peak = np.abs(data[6]).max()
    return data * (0.5 / fc_peak)


def write_wav_float(path: Path, data: np.ndarray, rate: int) -> None:
    """Write a multi-channel 32-bit float WAV (shape: channels x frames)."""
    channels, frames = data.shape
    interleaved = np.ascontiguousarray(data.T, dtype="<f4").tobytes()
    fmt = struct.pack("<HHIIHH", 3, channels, rate, rate * channels * 4, channels * 4, 32)
    fact = struct.pack("<I", frames)
    body = (
        b"WAVE"
        + b"fmt " + struct.pack("<I", len(fmt)) + fmt
        + b"fact" + struct.pack("<I", len(fact)) + fact
        + b"data" + struct.pack("<I", len(interleaved)) + interleaved
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"RIFF" + struct.pack("<I", len(body)) + body)


def ensure_builtin(path: Path, room: float) -> Path:
    """Write the builtin HRIR for this room amount if it isn't there yet."""
    target = path.with_name(f"builtin-room{int(round(room * 100)):03d}.wav")
    if not target.exists():
        write_wav_float(target, generate(room), RATE)
    return target
