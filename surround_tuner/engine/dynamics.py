"""The sound modes stage: night mode, dialogue boost, volume leveling and
footstep boost.

All four run in one small LADSPA plugin (``plugin/surround_tuner_dsp.c``)
that sees every channel at once, so it can compare the centre with the rest
and never shifts the sound image. PipeWire on the *host* loads it, so the
compiled file is copied from the app to ``~/.config/surround-tuner/plugins``.

The stage is always part of the graph and passes sound through untouched while
every mode is off. That way switching a mode on or off never restarts the
audio. It delays the sound by under 3 ms.
"""

from __future__ import annotations

import hashlib
import shutil
import subprocess
from pathlib import Path

from .. import paths
from ..model import CHANNELS, Profile

NODE = "modes"
LABEL = "surround_tuner_dynamics"
LIBRARY = "surround_tuner_dsp.so"
BYPASS = f"{NODE}:Bypass"
PACKAGE = Path(__file__).resolve().parent.parent
SOURCE = PACKAGE.parent / "plugin" / "surround_tuner_dsp.c"
CFLAGS = ("-O2", "-fPIC", "-shared", "-fvisibility=hidden")


def _clamp(value: float, lo: float, hi: float) -> float:
    return min(hi, max(lo, float(value)))


def controls(p: Profile) -> dict[str, float]:
    return {
        "Bypass": 0.0,
        "Level": 1.0 if p.leveling.enabled else 0.0,
        "Level target": _clamp(p.leveling.target_lufs, -40, -10),
        "Level boost": _clamp(p.leveling.max_boost_db, 0, 20),
        "Footsteps": _clamp(p.footsteps.amount, 0, 1) if p.footsteps.enabled else 0.0,
        "Dialogue": _clamp(p.dialogue.amount, 0, 1) if p.dialogue.enabled else 0.0,
        "Night": 1.0 if p.night.enabled else 0.0,
        "Night strength": _clamp(p.night.strength, 0, 1),
        "Night bass": _clamp(p.night.bass_cut_db, 0, 24),
    }


def add_stage(g, p: Profile, sources: dict[str, str], plugin: str) -> dict[str, str]:
    """Add the plugin to graph ``g`` and return each channel's new source port."""
    g.add(NODE, LABEL, control=controls(p), plugin=plugin)
    out = {}
    for ch in CHANNELS:
        g.link(sources[ch], f"{NODE}:In {ch}")
        out[ch] = f"{NODE}:Out {ch}"
    return out


# ---- the plugin file --------------------------------------------------------


def compile_plugin(dest: Path) -> bool:
    """Build the plugin from a source checkout. Installed copies come with it."""
    cc = shutil.which("cc") or shutil.which("gcc") or shutil.which("clang")
    if cc is None or not SOURCE.exists():
        return False
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".tmp")
    try:
        subprocess.run([cc, *CFLAGS, str(SOURCE), "-o", str(tmp)], check=True, capture_output=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return False
    tmp.replace(dest)
    return True


def ensure_plugin() -> str:
    """Path of the plugin where the host's PipeWire can load it, or "" when
    there is none. The name holds a hash of the content, so an app update is
    a new file and the engine restarts with it."""
    built = PACKAGE / "lib" / LIBRARY
    folder = paths.plugins_dir()
    try:
        if built.exists():
            data = built.read_bytes()
            dest = folder / f"surround_tuner_dsp-{hashlib.sha256(data).hexdigest()[:12]}.so"
            if not dest.exists():
                folder.mkdir(parents=True, exist_ok=True)
                tmp = dest.with_suffix(".tmp")
                tmp.write_bytes(data)
                tmp.chmod(0o755)
                tmp.replace(dest)
            return str(dest)
        if not SOURCE.exists():
            return ""
        digest = hashlib.sha256(SOURCE.read_bytes()).hexdigest()[:12]
        dest = folder / f"surround_tuner_dsp-{digest}.so"
        return str(dest) if dest.exists() or compile_plugin(dest) else ""
    except OSError:
        return ""


def remove_old_plugins(current: str) -> None:
    """Delete plugin files of earlier versions, once nothing loads them."""
    keep = Path(current).name
    for path in paths.plugins_dir().glob("surround_tuner_dsp-*.so"):
        if path.name != keep:
            path.unlink(missing_ok=True)
