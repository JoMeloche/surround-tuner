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
    # Optionally keep bands broad above a frequency: a narrow band there
    # corrects what one microphone position heard, not what you hear.
    max_q_high: float | None = None
    high_from_hz: float = 300.0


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


def _band_response(b: EqBand, grid: np.ndarray, cache: dict | None = None) -> np.ndarray:
    key = (b.kind, b.freq, b.q, b.gain_db)
    if cache is not None and key in cache:
        return cache[key]
    r = biquad.response_db(biquad.design(b.kind, b.freq, b.q, b.gain_db, RATE), grid, RATE)
    if cache is not None:
        if len(cache) > 20000:
            cache.clear()
        cache[key] = r
    return r


def _bands_response(bands: list[EqBand], grid: np.ndarray, cache: dict | None = None) -> np.ndarray:
    """Sum of the bands' responses in dB. ``cache`` (one per grid) saves
    recomputing bands the fit didn't change."""
    total = np.zeros(len(grid))
    for b in bands:
        total += _band_response(b, grid, cache)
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
    max_q = opt.max_q
    if opt.max_q_high is not None and band.freq > opt.high_from_hz:
        max_q = min(max_q, opt.max_q_high)
    band.q = float(min(max_q, max(opt.min_q, band.q)))
    band.gain_db = float(min(opt.max_boost_db, max(opt.max_cut_db, band.gain_db)))


# Cost of 1 dB of band gain, relative to 1 dB² of error at every point. Small,
# so it only decides between fits that are about equally good: it stops
# bands from fighting each other (a boost and a cut on the same spot) and
# drops bands that hardly help.
GAIN_COST = 0.1
FIGHT_COST = 0.1


def _cost(bands, grid, wanted, weight, opt: FitOptions, cache: dict | None = None) -> float:
    eq = _bands_response(bands, grid, cache)
    err = wanted - eq
    # The limits apply to the total, not to each band: two +3 dB bands on
    # the same spot are a +6 dB boost.
    over = np.clip(eq - opt.max_boost_db, 0, None) + np.clip(opt.max_cut_db - eq, 0, None)
    n = len(grid)
    return float(np.sum(weight * err * err) + 100.0 * np.sum(over * over)
                 + GAIN_COST * n * sum(abs(b.gain_db) for b in bands)
                 + FIGHT_COST * n * _fighting(bands))


def _fighting(bands) -> float:
    """dB of boost and cut that overlap: a cut with boosts on its flanks
    builds a narrower filter than ``max_q`` allows, out of bands that mostly
    cancel each other."""
    total = 0.0
    for i, a in enumerate(bands):
        for b in bands[i + 1:]:
            if a.gain_db * b.gain_db >= 0:
                continue
            near = 1.0 - abs(math.log2(a.freq / b.freq)) / 0.5
            if near > 0:
                total += near * min(abs(a.gain_db), abs(b.gain_db))
    return total


def _alignment(diff: np.ndarray, opt: FitOptions) -> float:
    """The level the response is aligned to the target by.

    A plain mean is dragged around by what the fit won't correct anyway: a
    speaker rolling off at the bottom of the range, or deep cancellation
    dips. Either makes the rest of the response look too loud, so the fit
    ends up cutting everything. Align on the part of the response that is
    within reach of the EQ instead: the median, then the mean of the points
    that are not far below it.
    """
    centre = float(np.median(diff))
    # diff is target - response, so a dip or roll-off shows as a large
    # positive diff.
    near = diff <= centre - opt.max_cut_db / 2
    return float(np.mean(diff[near])) if near.any() else centre


def fit(grid: np.ndarray, response_db: np.ndarray, target_db: np.ndarray | None = None,
        options: FitOptions | None = None) -> list[EqBand]:
    """Return peaking bands that move ``response_db`` toward ``target_db``.

    The response is first aligned to the target by its level inside the
    fitting range (see ``_alignment``), so only the shape is corrected
    (level is handled separately).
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
    diff = diff - _alignment(diff, opt)
    # Clip what we ask for: deep dips are not worth chasing.
    wanted = np.clip(diff, opt.max_cut_db, opt.max_boost_db)
    weight = np.ones_like(g)

    cache: dict = {}
    bands: list[EqBand] = []
    for _ in range(opt.max_bands):
        eq = _bands_response(bands, g, cache)
        residual = wanted - eq
        # Where the EQ is already at its limit, another band can't help.
        stuck = ((residual > 0) & (eq >= opt.max_boost_db - 0.1)) | ((residual < 0) & (eq <= opt.max_cut_db + 0.1))
        idx = int(np.argmax(np.where(stuck, 0.0, np.abs(residual))))
        if abs(residual[idx]) < opt.tolerance_db or stuck[idx]:
            break
        band = EqBand(kind="peaking", freq=float(g[idx]), q=_q_from_width(g, residual, idx),
                      gain_db=float(residual[idx]))
        _clamp(band, opt)
        bands.append(band)
        _refine(bands, g, wanted, weight, opt, cache=cache)

    for _ in range(3):
        if not _merge_stacked(bands, opt):
            break
        _refine(bands, g, wanted, weight, opt, cache=cache)
    _merge_stacked(bands, opt)
    bands = [b for b in bands if abs(b.gain_db) >= 0.3]
    for b in bands:
        b.freq = float(round(b.freq))
        b.q = round(b.q, 2)
        b.gain_db = round(b.gain_db, 1)
    return sorted(bands, key=lambda b: b.freq)


def _merge_stacked(bands: list[EqBand], opt: FitOptions) -> bool:
    """Merge bands of the same sign within 1/12 octave of each other into one:
    a stack of bands on one spot does the work of a single band (or gets
    round the per-band limits, which the cost already stops at the total)."""
    merged = False
    i = 0
    while i < len(bands):
        j = i + 1
        while j < len(bands):
            a, b = bands[i], bands[j]
            if a.gain_db * b.gain_db > 0 and abs(math.log2(a.freq / b.freq)) < 1 / 12:
                w = abs(a.gain_db) + abs(b.gain_db)
                a.freq = math.exp((abs(a.gain_db) * math.log(a.freq) + abs(b.gain_db) * math.log(b.freq)) / w)
                a.q = math.exp((abs(a.gain_db) * math.log(a.q) + abs(b.gain_db) * math.log(b.q)) / w)
                a.gain_db += b.gain_db
                _clamp(a, opt)
                del bands[j]
                merged = True
            else:
                j += 1
        i += 1
    return merged


def _refine(bands: list[EqBand], grid, wanted, weight, opt: FitOptions, rounds: int = 3,
            cache: dict | None = None) -> None:
    """Coordinate descent on every band's frequency, gain and Q."""
    steps = {"freq": 1.06, "gain_db": 0.5, "q": 1.15}
    for _ in range(rounds):
        for band in bands:
            for attr, step in steps.items():
                best = _cost(bands, grid, wanted, weight, opt, cache)
                for _ in range(6):
                    improved = False
                    for direction in (1, -1):
                        old = getattr(band, attr)
                        if attr == "gain_db":
                            setattr(band, attr, old + direction * step)
                        else:
                            setattr(band, attr, old * (step if direction > 0 else 1 / step))
                        _clamp(band, opt)
                        cost = _cost(bands, grid, wanted, weight, opt, cache)
                        if cost < best - 1e-9:
                            best = cost
                            improved = True
                            break
                        setattr(band, attr, old)
                    if not improved:
                        break


def predicted(grid: np.ndarray, response_db: np.ndarray, bands: list[EqBand]) -> np.ndarray:
    return response_db + _bands_response(bands, np.asarray(grid, dtype=float))
