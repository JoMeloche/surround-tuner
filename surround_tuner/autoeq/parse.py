"""Read frequency response files: FRD, REW text exports, AutoEq CSV."""

from __future__ import annotations

import re
from pathlib import Path

import numpy as np

from ..dsp import sweep

GRID = sweep.log_grid(48)
_SPLIT = re.compile(r"[,;\t ]+")


def parse_text(text: str) -> tuple[np.ndarray, np.ndarray]:
    """Return (freqs, dB) sorted by frequency.

    Lines that don't start with two numbers are skipped (headers, comments).
    For CSV files with a header, the "raw" column is used when present,
    otherwise the second column.
    """
    column = 1
    freqs: list[float] = []
    values: list[float] = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line[0] in "*#;\"'/":
            continue
        parts = [p for p in _SPLIT.split(line) if p]
        try:
            f = float(parts[0])
        except (ValueError, IndexError):
            # A header row: look for a "raw" column.
            names = [p.strip().lower() for p in re.split(r"[,;\t]+", line)]
            if "raw" in names:
                column = names.index("raw")
            continue
        if len(parts) <= column:
            continue
        try:
            v = float(parts[column])
        except ValueError:
            continue
        if f > 0:
            freqs.append(f)
            values.append(v)
    if len(freqs) < 2:
        raise ValueError("no frequency response data found in the file")
    order = np.argsort(freqs)
    f = np.array(freqs)[order]
    v = np.array(values)[order]
    return f, v


def to_grid(freqs: np.ndarray, db: np.ndarray, grid: np.ndarray = GRID) -> np.ndarray:
    """Resample onto a log grid; values beyond the file's range stay flat."""
    return np.interp(np.log(grid), np.log(freqs), db)


def load_response(path: str | Path) -> np.ndarray:
    freqs, db = parse_text(Path(path).read_text(errors="replace"))
    return to_grid(freqs, db)
