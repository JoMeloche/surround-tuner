"""The version must be the same everywhere it is written down."""

import re
from pathlib import Path

from surround_tuner import __version__

ROOT = Path(__file__).resolve().parent.parent


def test_versions_match():
    meson = re.search(r"version: '([^']+)'", (ROOT / "meson.build").read_text()).group(1)
    pyproject = re.search(r'^version = "([^"]+)"', (ROOT / "pyproject.toml").read_text(), re.M).group(1)
    metainfo = (ROOT / "data" / "io.github.jomeloche.SurroundTuner.metainfo.xml").read_text()
    newest_release = re.search(r'<release version="([^"]+)"', metainfo).group(1)
    assert __version__ == meson == pyproject == newest_release
