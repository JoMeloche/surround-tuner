"""Fit parametric EQ bands so a measured response follows a target curve.

Used by room correction (measured in-room responses) and Auto EQ (published
speaker or headphone responses).

The fitter cuts peaks more readily than it fills dips: room dips are usually
cancellations that boosting can't fix and that only waste amplifier power.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from ..model import EqBand
from . import biquad

RATE = 48000.0


@dataclass
class FitOptions:
    f_lo: float = 20.0
    f_hi: float = 16000.0
    max_bands: int = 10
    max_boost_db: float = 3.0
    max_cut_db: float = -12.0
    min_q: float = 0.5
    max_q: float = 8.0
    tolerance_db: float = 1.0


def target_curve(grid: np.ndarray, kind: str = "flat") -> np.ndarray:
    """Target response in dB (0 dB at 1 kHz).

    * ``flat``: flat.
    * ``house``: the "warm" in-room curve most people prefer, +4 dB in the
      deep bass easing to a gentle downward tilt in the treble.
    * ``harman``: an approximation of the Harman over-ear headphone target.
    """
    f = np.asarray(grid, dtype=float)
    if kind == "flat":
        return np.zeros_like(f)
    if kind == "house":
        bass = 4.0 / (1 + (f / 90.0) ** 2)
        tilt = -0.8 * np.log2(np.maximum(f, 1000.0) / 1000.0)
        return bass + tilt
    if kind == "harman":
        bass = 6.0 / (1 + (f / 105.0) ** 2)
        presence = 8.0 * np.exp(-0.5 * (np.log2(f / 2900.0) / 0.55) ** 2)
        treble = -2.5 * np.clip(np.log2(f / 5000.0), 0, None)
        return bass + presence + treble
    raise ValueError(f"unknown target: {kind}")


def _bands_response(bands: list[EqBand], grid: np.ndarray) -> np.ndarray:
    total = np.zeros(len(grid))
    for b in bands:
        total += biquad.response_db(biquad.design(b.kind, b.freq, b.q, b.gain_db, RATE), grid, RATE)
    return total


def _q_from_width(grid: np.ndarray, residual: np.ndarray, idx: int) -> float:
    """Q from how wide the deviation is at half its height."""
    half = residual[idx] / 2
    sign = np.sign(residual[idx])
    lo = idx
    while lo > 0 and sign * residual[lo] > sign * half:
        lo -= 1
    hi = idx
    while hi < len(grid) - 1 and sign * residual[hi] > sign * half:
        hi += 1
    bw = max(math.log2(grid[hi] / grid[lo]), 0.05)
    return math.sqrt(2 ** bw) / (2 ** bw - 1)


def _clamp(band: EqBand, opt: FitOptions) -> None:
    band.freq = float(min(opt.f_hi, max(opt.f_lo, band.freq)))
    band.q = float(min(opt.max_q, max(opt.min_q, band.q)))
    band.gain_db = float(min(opt.max_boost_db, max(opt.max_cut_db, band.gain_db)))


def _cost(bands, grid, wanted, weight) -> float:
    err = wanted - _bands_response(bands, grid)
    return float(np.sum(weight * err * err))


def fit(grid: np.ndarray, response_db: np.ndarray, target_db: np.ndarray | None = None,
        options: FitOptions | None = None) -> list[EqBand]:
    """Return peaking bands that move ``response_db`` toward ``target_db``.

    The response is first aligned to the target by its average level inside
    the fitting range, so only the shape is corrected (level is handled
    separately).
    """
    opt = options or FitOptions()
    grid = np.asarray(grid, dtype=float)
    if target_db is None:
        target_db = np.zeros_like(grid)
    sel = (grid >= opt.f_lo) & (grid <= opt.f_hi)
    if sel.sum() < 4:
        return []
    g = grid[sel]
    diff = (target_db - response_db)[sel]
    diff = diff - np.mean(diff)
    # Clip what we ask for: deep dips are not worth chasing.
    wanted = np.clip(diff, opt.max_cut_db, opt.max_boost_db)
    weight = np.ones_like(g)

    bands: list[EqBand] = []
    for _ in range(opt.max_bands):
        residual = wanted - _bands_response(bands, g)
        idx = int(np.argmax(np.abs(residual)))
        if abs(residual[idx]) < opt.tolerance_db:
            break
        band = EqBand(kind="peaking", freq=float(g[idx]), q=_q_from_width(g, residual, idx),
                      gain_db=float(residual[idx]))
        _clamp(band, opt)
        bands.append(band)
        _refine(bands, g, wanted, weight, opt)

    bands = [b for b in bands if abs(b.gain_db) >= 0.3]
    for b in bands:
        b.freq = float(round(b.freq))
        b.q = round(b.q, 2)
        b.gain_db = round(b.gain_db, 1)
    return sorted(bands, key=lambda b: b.freq)


def _refine(bands: list[EqBand], grid, wanted, weight, opt: FitOptions, rounds: int = 3) -> None:
    """Coordinate descent on every band's frequency, gain and Q."""
    steps = {"freq": 1.06, "gain_db": 0.5, "q": 1.15}
    for _ in range(rounds):
        for band in bands:
            for attr, step in steps.items():
                best = _cost(bands, grid, wanted, weight)
                for _ in range(6):
                    improved = False
                    for direction in (1, -1):
                        old = getattr(band, attr)
                        if attr == "gain_db":
                            setattr(band, attr, old + direction * step)
                        else:
                            setattr(band, attr, old * (step if direction > 0 else 1 / step))
                        _clamp(band, opt)
                        cost = _cost(bands, grid, wanted, weight)
                        if cost < best - 1e-9:
                            best = cost
                            improved = True
                            break
                        setattr(band, attr, old)
                    if not improved:
                        break


def predicted(grid: np.ndarray, response_db: np.ndarray, bands: list[EqBand]) -> np.ndarray:
    return response_db + _bands_response(bands, np.asarray(grid, dtype=float))
