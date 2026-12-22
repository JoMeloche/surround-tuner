"""Turn a Profile into a PipeWire filter-chain graph.

Speaker mode, per channel::

    input -> copy -> [LR4 high-pass] -> master EQ -> speaker EQ -> delay -> gain -> [invert] -> output
                  \\-> [LR4 low-pass] --------------------------------> bass mixer -> LFE chain

The sound modes (night mode, dialogue boost, volume leveling and footstep
boost) run first, on all channels at once (see ``dynamics.py``).

With Virtual 3D on, a stage between the inputs and these chains adds the
virtual height speakers, width and lift (see ``virtual3d.py``).

Headphone mode convolves each of the 7 main channels with a left-ear and a
right-ear impulse response (HRIR) and mixes them into a binaural stereo pair.

Values that can change while audio plays (gains, delays, peaking EQ) are
filter controls. Everything else is part of the graph's *topology*; when the
topology changes the engine is restarted, otherwise controls are updated live.
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass, field
from typing import Any

from ..dsp import biquad
from ..model import CHANNELS, MAIN_CHANNELS, MODE_HEADPHONES, EqBand, Profile
from . import dynamics, virtual3d

MAX_DELAY_S = 1.0

# Channel indices in a 14-channel HeSuVi HRIR file: (left ear, right ear).
HESUVI_CHANNELS = {
    "FL": (0, 1),
    "SL": (2, 3),
    "RL": (4, 5),
    "FC": (6, 13),
    "FR": (8, 7),
    "SR": (10, 9),
    "RR": (12, 11),
}


def db_to_lin(db: float) -> float:
    return 10 ** (db / 20)


def _mixer_gain(db: float) -> float:
    # The builtin mixer accepts gains between 0 and 10 (+20 dB).
    return min(10.0, max(0.0, db_to_lin(db)))


@dataclass
class Graph:
    nodes: list[dict[str, Any]] = field(default_factory=list)
    links: list[dict[str, str]] = field(default_factory=list)
    inputs: list[str | None] = field(default_factory=list)
    outputs: list[str | None] = field(default_factory=list)
    channels_in: tuple[str, ...] = CHANNELS
    channels_out: tuple[str, ...] = CHANNELS

    # ---- building -------------------------------------------------------

    def add(self, name: str, label: str, control: dict[str, float] | None = None,
            config: dict[str, Any] | None = None, plugin: str | None = None) -> str:
        """``plugin`` is the path of a LADSPA plugin; without it ``label`` is
        one of PipeWire's builtin filters."""
        node: dict[str, Any] = {"type": "ladspa" if plugin else "builtin", "name": name, "label": label}
        if plugin:
            node["plugin"] = plugin
        if config is not None:
            node["config"] = config
        if control:
            node["control"] = dict(control)
        self.nodes.append(node)
        return name

    def link(self, out_port: str, in_port: str) -> None:
        self.links.append({"output": out_port, "input": in_port})

    def chain(self, cur: str, name: str, label: str, control=None, config=None,
              in_port: str = "In", out_port: str = "Out") -> str:
        """Append a node after port ``cur`` and return the new output port."""
        self.add(name, label, control, config)
        self.link(cur, f"{name}:{in_port}")
        return f"{name}:{out_port}"

    # ---- inspection -----------------------------------------------------

    def controls(self) -> dict[str, float]:
        """All live-adjustable values as ``"node:Control" -> value``."""
        out: dict[str, float] = {}
        for node in self.nodes:
            for key, value in node.get("control", {}).items():
                out[f"{node['name']}:{key}"] = value
        return out

    def topology(self) -> dict[str, Any]:
        nodes = [{k: v for k, v in n.items() if k != "control"} for n in self.nodes]
        return {
            "nodes": nodes,
            "links": self.links,
            "inputs": self.inputs,
            "outputs": self.outputs,
            "in": list(self.channels_in),
            "out": list(self.channels_out),
        }

    def signature(self) -> str:
        blob = json.dumps(self.topology(), sort_keys=True).encode()
        return hashlib.sha256(blob).hexdigest()[:16]

    def filter_graph(self) -> dict[str, Any]:
        return {
            "nodes": self.nodes,
            "links": self.links,
            "inputs": self.inputs,
            "outputs": self.outputs,
        }


def _raw_config(kind: str, freq: float, q: float, gain_db: float = 0.0) -> dict[str, Any]:
    coeffs = []
    for rate in biquad.COMMON_RATES:
        c = biquad.design(kind, freq, q, gain_db, rate).as_dict()
        coeffs.append({"rate": rate, **c})
    return {"coefficients": coeffs}


def _add_eq(g: Graph, cur: str, prefix: str, bands: list[EqBand]) -> str:
    for i, band in enumerate(bands):
        if not band.enabled:
            continue
        name = f"{prefix}{i}"
        if band.kind == "peaking":
            cur = g.chain(cur, name, "bq_peaking",
                          control={"Freq": float(band.freq), "Q": float(band.q), "Gain": float(band.gain_db)})
        else:
            cur = g.chain(cur, name, "bq_raw", config=_raw_config(band.kind, band.freq, band.q, band.gain_db))
    return cur


def _add_lr4(g: Graph, cur: str, prefix: str, kind: str, freq: float) -> str:
    """Linkwitz-Riley 4th order: two cascaded Butterworth sections."""
    cfg = _raw_config(kind, freq, biquad.BUTTERWORTH_Q)
    cur = g.chain(cur, f"{prefix}1", "bq_raw", config=cfg)
    return g.chain(cur, f"{prefix}2", "bq_raw", config=cfg)


def _add_inputs(g: Graph, p: Profile, v3_path: str, with_width: bool, dsp_path: str) -> dict[str, str]:
    """One copy node per input channel, then the sound modes, then Virtual 3D
    if it is on. Returns the port each channel's processing starts from."""
    sources = {}
    for ch in CHANNELS:
        n = ch.lower()
        g.add(f"in_{n}", "copy")
        g.inputs.append(f"in_{n}:In")
        sources[ch] = f"in_{n}:Out"
    if dsp_path:
        sources = dynamics.add_stage(g, p, sources, dsp_path)
    if p.virtual3d.enabled and v3_path:
        sources = virtual3d.add_stage(g, p.virtual3d, sources, v3_path, with_width=with_width)
    return sources


def build_speaker_graph(p: Profile, v3_path: str = "", dsp_path: str = "") -> Graph:
    g = Graph()
    sources = _add_inputs(g, p, v3_path, with_width=True, dsp_path=dsp_path)
    delays = p.channel_delays_s()
    lfe = p.speakers["LFE"]
    bass_on = p.bass.enabled and lfe.enabled
    xover = float(p.bass.crossover_hz)

    if bass_on:
        ctrl = {f"Gain {i + 1}": 1.0 for i in range(len(MAIN_CHANNELS))}
        ctrl["Gain 8"] = _mixer_gain(p.bass.lfe_gain_db)
        g.add("bass", "mixer", control=ctrl)

    for ch in CHANNELS:
        n = ch.lower()
        spk = p.speakers[ch]
        cur = sources[ch]

        level = spk.level_db + p.preamp_db
        if ch == "LFE":
            level += p.bass.sub_level_db
            if bass_on:
                g.link(cur, "bass:In 8")
                cur = "bass:Out"
            else:
                level += p.bass.lfe_gain_db
        elif bass_on and spk.enabled and not spk.large:
            k = MAIN_CHANNELS.index(ch) + 1
            low = _add_lr4(g, cur, f"lp_{n}_", "lowpass", xover)
            g.link(low, f"bass:In {k}")
            cur = _add_lr4(g, cur, f"hp_{n}_", "highpass", xover)

        cur = _add_eq(g, cur, f"seq_{n}_", spk.speaker_eq)
        if p.room.enabled:
            cur = _add_eq(g, cur, f"req_{n}_", spk.room_eq)
        cur = _add_eq(g, cur, f"meq_{n}_", p.master_eq)
        cur = _add_eq(g, cur, f"eq_{n}_", spk.eq)
        cur = g.chain(cur, f"delay_{n}", "delay",
                      control={"Delay (s)": round(delays[ch], 6)},
                      config={"max-delay": MAX_DELAY_S})
        gain = _mixer_gain(level) if spk.enabled else 0.0
        cur = g.chain(cur, f"gain_{n}", "mixer", control={"Gain 1": gain},
                      in_port="In 1")
        if spk.invert:
            cur = g.chain(cur, f"inv_{n}", "invert")
        g.outputs.append(cur)

    return g


def build_headphone_graph(p: Profile, hrir_path: str, v3_path: str = "", dsp_path: str = "") -> Graph:
    g = Graph(channels_out=("FL", "FR"))
    # Headphones have no crosstalk to cancel, so Virtual 3D brings height
    # and lift only.
    sources = _add_inputs(g, p, v3_path, with_width=False, dsp_path=dsp_path)
    ear_mix = {"l": "mix_l", "r": "mix_r"}
    for name in ear_mix.values():
        ctrl = {}
        for i, ch in enumerate(CHANNELS):
            spk = p.speakers[ch]
            db = spk.level_db + (p.headphones.lfe_gain_db if ch == "LFE" else 0.0)
            ctrl[f"Gain {i + 1}"] = _mixer_gain(db) if spk.enabled else 0.0
        g.add(name, "mixer", control=ctrl)

    for i, ch in enumerate(CHANNELS):
        n = ch.lower()
        src = sources[ch]
        if ch == "LFE":
            g.link(src, f"mix_l:In {i + 1}")
            g.link(src, f"mix_r:In {i + 1}")
            continue
        left, right = HESUVI_CHANNELS[ch]
        for ear, idx in (("l", left), ("r", right)):
            conv = f"conv_{n}_{ear}"
            g.add(conv, "convolver", config={"filename": hrir_path, "channel": idx})
            g.link(src, f"{conv}:In")
            g.link(f"{conv}:Out", f"{ear_mix[ear]}:In {i + 1}")

    for ear in ("l", "r"):
        cur = f"{ear_mix[ear]}:Out"
        cur = _add_eq(g, cur, f"heq_{ear}_", p.headphones.eq)
        cur = _add_eq(g, cur, f"meq_{ear}_", p.master_eq)
        cur = g.chain(cur, f"out_{ear}", "mixer", control={"Gain 1": _mixer_gain(p.preamp_db)},
                      in_port="In 1")
        g.outputs.append(cur)
    return g


def build_graph(p: Profile, hrir_path: str = "", v3_path: str = "", dsp_path: str = "") -> Graph:
    """``v3_path`` is the Virtual 3D kernel file and ``dsp_path`` the sound
    modes plugin; without one, its stage is left out."""
    if p.mode == MODE_HEADPHONES:
        return build_headphone_graph(p, hrir_path, v3_path, dsp_path)
    return build_speaker_graph(p, v3_path, dsp_path)


def total_eq_response(bands: list[EqBand], freqs, rate: float = 48000.0):
    """Combined response in dB of a list of EQ bands, for drawing curves."""
    import numpy as np

    total = np.zeros(len(freqs))
    for band in bands:
        if band.enabled:
            total += biquad.response_db(biquad.design(band.kind, band.freq, band.q, band.gain_db, rate), freqs, rate)
    return total


def suggested_preamp_db(p: Profile) -> float:
    """Headroom needed so the largest EQ boost cannot clip."""
    freqs = biquad.log_frequencies(512)
    worst = 0.0
    master = total_eq_response(p.master_eq, freqs)
    if p.mode == MODE_HEADPHONES:
        curve = master + total_eq_response(p.headphones.eq, freqs)
        worst = float(curve.max())
        return -math.ceil(worst * 2) / 2 if worst > 0 else 0.0
    for spk in p.speakers.values():
        if spk.enabled:
            curve = master + total_eq_response(spk.eq, freqs) + spk.level_db
            curve = curve + total_eq_response(spk.speaker_eq, freqs)
            if p.room.enabled:
                curve = curve + total_eq_response(spk.room_eq, freqs)
            worst = max(worst, float(curve.max()))
    return -math.ceil(worst * 2) / 2 if worst > 0 else 0.0
