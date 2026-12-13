"""Exponential sine sweep measurement (Farina's method).

All speakers are measured in one recording: each channel plays the same sweep
in its own time slot. Because the slots come from one continuous playback,
the arrival time differences between speakers are exact, which gives their
relative distances without knowing the sound card's latency.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

RATE = 48000


def exp_sweep(f1: float, f2: float, seconds: float, rate: int = RATE) -> tuple[np.ndarray, np.ndarray]:
    """Return (sweep, inverse filter). Convolving a recording of the sweep with
    the inverse filter yields the impulse response."""
    n = int(seconds * rate)
    t = np.arange(n) / rate
    k = math.log(f2 / f1)
    sweep = np.sin(2 * math.pi * f1 * seconds / k * (np.exp(t * k / seconds) - 1))
    # Short fades avoid clicks at the ends.
    fade_in, fade_out = int(0.05 * rate), int(0.01 * rate)
    sweep[:fade_in] *= np.sin(np.linspace(0, math.pi / 2, fade_in)) ** 2
    sweep[-fade_out:] *= np.cos(np.linspace(0, math.pi / 2, fade_out)) ** 2
    # Inverse: time-reversed sweep with a -6 dB/octave envelope to undo the
    # sweep's pink spectrum.
    envelope = np.exp(-t * k / seconds)
    inverse = sweep[::-1] * envelope
    # Normalise so a direct loopback gives a unit impulse.
    peak = np.max(np.abs(fft_convolve(sweep, inverse)))
    return sweep, inverse / peak


def fft_convolve(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    n = len(a) + len(b) - 1
    size = 1 << (n - 1).bit_length()
    out = np.fft.irfft(np.fft.rfft(a, size) * np.fft.rfft(b, size), size)
    return out[:n]


@dataclass
class Plan:
    """Where each channel's sweep sits in the multichannel test signal."""

    channels: list[str]
    rate: int = RATE
    sweep_s: float = 3.0
    gap_s: float = 1.8
    lead_s: float = 0.5
    f1: float = 15.0
    f2: float = 22000.0
    level_db: float = -12.0
    starts: list[int] = field(default_factory=list)

    @property
    def slot_samples(self) -> int:
        return int((self.sweep_s + self.gap_s) * self.rate)

    @property
    def duration_s(self) -> float:
        return self.lead_s + len(self.channels) * (self.sweep_s + self.gap_s)


def build_signal(plan: Plan, all_channels: list[str]) -> np.ndarray:
    """Multichannel test signal (channels x frames) in ``all_channels`` order."""
    sweep, _ = exp_sweep(plan.f1, plan.f2, plan.sweep_s, plan.rate)
    sweep = sweep * 10 ** (plan.level_db / 20)
    total = int(plan.duration_s * plan.rate)
    out = np.zeros((len(all_channels), total), dtype=np.float32)
    plan.starts = []
    for i, ch in enumerate(plan.channels):
        start = int(plan.lead_s * plan.rate) + i * plan.slot_samples
        plan.starts.append(start)
        out[all_channels.index(ch), start:start + len(sweep)] = sweep
    return out


@dataclass
class ChannelResult:
    channel: str
    arrival_s: float  # relative to the slot start, includes system latency
    snr_db: float
    freqs: np.ndarray
    response_db: np.ndarray  # unsmoothed magnitude, dB

    @property
    def ok(self) -> bool:
        return self.snr_db >= 20.0


def _arrival(ir: np.ndarray) -> int:
    """Index of the direct sound: first sample reaching 50 % of the peak.
    Picking the first strong peak (not the largest) ignores reflections."""
    env = np.abs(ir)
    peak = env.max()
    if peak <= 0:
        return int(np.argmax(env))
    return int(np.argmax(env >= 0.5 * peak))


def analyse(recording: np.ndarray, plan: Plan, window_s: float = 0.5) -> list[ChannelResult]:
    """Turn one mono recording of the whole plan into per-channel responses."""
    _, inverse = exp_sweep(plan.f1, plan.f2, plan.sweep_s, plan.rate)
    ir_all = fft_convolve(recording.astype(float), inverse)
    offset = len(inverse) - 1  # a sweep starting at s peaks at s + offset
    results = []
    pre = int(0.005 * plan.rate)
    win = int(window_s * plan.rate)
    for ch, start in zip(plan.channels, plan.starts):
        lo = start + offset
        hi = min(lo + int(plan.gap_s * 0.9 * plan.rate), len(ir_all))
        seg = ir_all[lo:hi]
        if len(seg) < win:
            seg = np.pad(seg, (0, win - len(seg)))
        arrival = _arrival(seg)
        a = max(0, arrival - pre)
        ir = seg[a:a + win].copy()
        if len(ir) < win:
            ir = np.pad(ir, (0, win - len(ir)))
        # Half-Hann fade-out over the last 40 % keeps low-frequency room
        # behaviour while trimming the noise tail.
        tail = int(win * 0.4)
        ir[-tail:] *= np.hanning(2 * tail)[tail:]
        noise = seg[int(len(seg) * 0.75):]
        noise_rms = np.sqrt(np.mean(noise ** 2)) + 1e-12
        snr = 20 * np.log10(np.abs(seg).max() / noise_rms + 1e-12)
        spec = np.fft.rfft(ir, 1 << (win - 1).bit_length())
        freqs = np.fft.rfftfreq(1 << (win - 1).bit_length(), 1 / plan.rate)
        mag = 20 * np.log10(np.abs(spec) + 1e-12)
        results.append(ChannelResult(ch, arrival / plan.rate, float(snr), freqs[1:], mag[1:]))
    return results


def log_grid(n_per_octave: int = 48, lo: float = 15.0, hi: float = 22000.0) -> np.ndarray:
    octaves = math.log2(hi / lo)
    return lo * 2 ** (np.arange(int(octaves * n_per_octave) + 1) / n_per_octave)


def smooth(freqs: np.ndarray, mag_db: np.ndarray, grid: np.ndarray, fraction: float = 6.0) -> np.ndarray:
    """Fractional-octave smoothing (power average) sampled on ``grid``."""
    power = 10 ** (mag_db / 10)
    cum = np.concatenate([[0.0], np.cumsum(power)])
    half = 2 ** (1 / (2 * fraction))
    lo = np.searchsorted(freqs, grid / half)
    hi = np.searchsorted(freqs, grid * half)
    hi = np.maximum(hi, lo + 1)
    hi = np.minimum(hi, len(freqs))
    lo = np.minimum(lo, hi - 1)
    avg = (cum[hi] - cum[lo]) / (hi - lo)
    return 10 * np.log10(avg + 1e-20)


def band_level(grid: np.ndarray, smoothed_db: np.ndarray, lo: float, hi: float) -> float:
    sel = (grid >= lo) & (grid <= hi)
    return float(np.mean(smoothed_db[sel])) if sel.any() else float(np.mean(smoothed_db))
