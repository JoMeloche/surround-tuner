"""The AutoEq headphone database (github.com/jaakkopasanen/AutoEq).

The index and the per-headphone ParametricEQ.txt files are read from
raw.githubusercontent.com and cached locally.
"""

from __future__ import annotations

import re
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from .. import paths
from ..model import EqBand

RAW = "https://raw.githubusercontent.com/jaakkopasanen/AutoEq/master/results"
USER_AGENT = "SurroundTuner/0.1"
TIMEOUT = 20

_ENTRY = re.compile(r"^- \[(?P<name>.+?)\]\(\./(?P<path>[^)]+(?:\([^)]*\)[^)]*)*)\)(?: by (?P<source>.+))?$")
_FILTER = re.compile(
    r"Filter\s*\d*:\s*ON\s+(?P<type>PK|LSC|HSC|LS|HS|LP|HP|NO)\s+Fc\s+(?P<fc>[\d.]+)\s*Hz"
    r"(?:\s+Gain\s+(?P<gain>-?[\d.]+)\s*dB)?(?:\s+Q\s+(?P<q>[\d.]+))?",
    re.IGNORECASE,
)
_KINDS = {"PK": "peaking", "LSC": "lowshelf", "LS": "lowshelf", "HSC": "highshelf",
          "HS": "highshelf", "LP": "lowpass", "HP": "highpass", "NO": "notch"}


@dataclass(frozen=True)
class Headphone:
    name: str
    path: str  # URL-encoded path under results/
    source: str

    @property
    def label(self) -> str:
        return f"{self.name} · {self.source}" if self.source else self.name

    @property
    def eq_url(self) -> str:
        folder = urllib.parse.unquote(self.path.rstrip("/"))
        leaf = folder.rsplit("/", 1)[-1]
        return f"{RAW}/{urllib.parse.quote(folder)}/{urllib.parse.quote(leaf + ' ParametricEQ.txt')}"


def cache_dir() -> Path:
    return paths.app_dir() / "autoeq-cache"


def _fetch(url: str, cache_name: str, refresh: bool = False) -> str:
    cache = cache_dir() / cache_name
    if cache.exists() and not refresh:
        return cache.read_text()
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
        text = resp.read().decode("utf-8", errors="replace")
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(text)
    return text


def parse_index(text: str) -> list[Headphone]:
    out = []
    for line in text.splitlines():
        m = _ENTRY.match(line.strip())
        if m:
            out.append(Headphone(m["name"], m["path"], (m["source"] or "").strip()))
    return out


def load_index(refresh: bool = False) -> list[Headphone]:
    return parse_index(_fetch(f"{RAW}/INDEX.md", "INDEX.md", refresh))


def search(index: list[Headphone], query: str, limit: int = 30) -> list[Headphone]:
    words = query.lower().split()
    if not words:
        return []
    hits = [h for h in index if all(w in h.name.lower() for w in words)]
    # Exact-ish names first, then shorter names.
    hits.sort(key=lambda h: (h.name.lower() != query.lower(), len(h.name), _source_rank(h.source), h.source))
    return hits[:limit]


# Measurement sources AutoEq itself recommends first.
_PREFERRED = ("oratory1990", "crinacle", "Rtings", "Innerfidelity", "Headphone.com")


def _source_rank(source: str) -> int:
    for i, name in enumerate(_PREFERRED):
        if source.startswith(name):
            return i
    return len(_PREFERRED)


def parse_parametric_eq(text: str) -> tuple[list[EqBand], float]:
    """Parse an Equalizer APO style ParametricEQ.txt into (bands, preamp dB)."""
    preamp = 0.0
    bands = []
    for line in text.splitlines():
        line = line.strip()
        m = re.match(r"Preamp:\s*(-?[\d.]+)\s*dB", line, re.IGNORECASE)
        if m:
            preamp = float(m.group(1))
            continue
        m = _FILTER.search(line)
        if m:
            bands.append(EqBand(
                kind=_KINDS[m["type"].upper()],
                freq=float(m["fc"]),
                q=float(m["q"]) if m["q"] else 0.71,
                gain_db=float(m["gain"]) if m["gain"] else 0.0,
            ))
    return bands, preamp


def download_eq(headphone: Headphone) -> tuple[list[EqBand], float]:
    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", urllib.parse.unquote(headphone.path))
    return parse_parametric_eq(_fetch(headphone.eq_url, f"{safe}.txt"))
