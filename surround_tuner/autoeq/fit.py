"""Fit EQ to a published or measured speaker/headphone response."""

from __future__ import annotations

import numpy as np

from ..dsp import eqfit
from ..model import EqBand


def preamp_for(grid: np.ndarray, bands: list[EqBand]) -> float:
    """Negative preamp that cancels the largest boost of the bands."""
    if not bands:
        return 0.0
    peak = float(np.max(eqfit._bands_response(bands, np.asarray(grid, dtype=float))))
    return -round(max(0.0, peak) * 10) / 10


def autoeq_from_response(grid: np.ndarray, response_db: np.ndarray, target: str = "flat",
                         options: eqfit.FitOptions | None = None) -> tuple[list[EqBand], float]:
    opt = options or eqfit.FitOptions(f_lo=20.0, f_hi=16000.0, max_bands=10, max_boost_db=6.0)
    bands = eqfit.fit(grid, response_db, eqfit.target_curve(grid, target), opt)
    return bands, preamp_for(grid, bands)
