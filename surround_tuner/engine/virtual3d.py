"""The Virtual 3D stage of the filter-chain graph.

It sits right after the inputs, before bass management and EQ, and returns a
new source port for each channel. For the front pair (and the same way for
the rear pair)::

    FL ──┬───────────────────────────────────────── × (1 − lift) ─┐
         ├── lift filter ─────────────────────────── × lift ──────┤
    S = (FL − FR) / 2 ──┬── crosstalk canceller ──── × width ─────┼─► FL
                        └─(+ SL)── height filter ─── × height ────┘

The amounts are mixer gains, so moving a slider updates the running graph
without a restart. Switching it on or off fades between its input and output
(``Graph.fade``). Only another elevation (a different kernel file) changes
the graph's shape.
"""

from __future__ import annotations

from ..dsp import virtual3d as k
from ..model import Virtual3D

# (left, right, left side, right side, widen kernel, left/right height
# kernels, width scale). The rears are further from the ideal crosstalk
# geometry, so they get less of it.
PAIRS = (
    ("FL", "FR", "SL", "SR", k.WIDEN_FRONT, k.HEIGHT_FL, k.HEIGHT_FR, 1.0),
    ("RL", "RR", "SL", "SR", k.WIDEN_REAR, k.HEIGHT_RL, k.HEIGHT_RR, 0.7),
)
LIFTED = {"FC": k.LIFT_FC, "FL": k.LIFT_FRONT, "FR": k.LIFT_FRONT}
WIDTH_GAIN = 0.8  # width 100% stops short of full cancellation, which sounds phasey


def _clamp01(x: float) -> float:
    return min(1.0, max(0.0, float(x)))


def controls(v: Virtual3D, channel: str, with_width: bool = True) -> dict[str, float]:
    """Mixer gains of one channel's output mixer ``v3_<ch>``."""
    lift = _clamp01(v.lift) if channel in LIFTED else 0.0
    gains = {"Gain 1": 1.0 - lift}
    if channel in LIFTED:
        gains["Gain 2"] = lift
    for left, right, *_rest, scale in PAIRS:
        if channel in (left, right):
            if with_width:
                gains["Gain 3"] = _clamp01(v.width) * WIDTH_GAIN * scale
            gains["Gain 4"] = _clamp01(v.height)
    return gains


def add_stage(g, v: Virtual3D, sources: dict[str, str], kernel_file: str,
              with_width: bool = True) -> dict[str, str]:
    """Add the Virtual 3D nodes to graph ``g`` and return the new source port
    of every channel. Channels it doesn't touch keep their port."""
    out = dict(sources)

    def conv(name: str, index: int) -> str:
        g.add(name, "convolver", config={"filename": kernel_file, "channel": index})
        return name

    # One output mixer per processed channel, with the direct sound on In 1.
    processed = [c for pair in PAIRS for c in pair[:2]] + ["FC"]
    for ch in processed:
        n = ch.lower()
        g.add(f"v3_{n}", "mixer", control=controls(v, ch, with_width))
        g.link(sources[ch], f"v3_{n}:In 1")
        out[ch] = f"v3_{n}:Out"

    for ch, index in LIFTED.items():
        n = ch.lower()
        conv(f"v3_lift_{n}", index)
        g.link(sources[ch], f"v3_lift_{n}:In")
        g.link(f"v3_lift_{n}:Out", f"v3_{n}:In 2")

    side_gain = _clamp01(v.side_to_height)
    for left, right, side_l, side_r, widen, h_left, h_right, _scale in PAIRS:
        for a, b, side, h_index in ((left, right, side_l, h_left), (right, left, side_r, h_right)):
            na, nb = a.lower(), b.lower()
            # Side signal (a - b) / 2, through an inverted copy of b.
            g.add(f"v3_inv_{nb}_{na}", "invert")
            g.link(sources[b], f"v3_inv_{nb}_{na}:In")
            g.add(f"v3_s_{na}", "mixer", control={"Gain 1": 0.5, "Gain 2": 0.5})
            g.link(sources[a], f"v3_s_{na}:In 1")
            g.link(f"v3_inv_{nb}_{na}:Out", f"v3_s_{na}:In 2")
            s = f"v3_s_{na}:Out"

            if with_width:
                conv(f"v3_w_{na}", widen)
                g.link(s, f"v3_w_{na}:In")
                g.link(f"v3_w_{na}:Out", f"v3_{na}:In 3")

            # Height source: the pair's side signal plus some of the side speaker.
            g.add(f"v3_hs_{na}", "mixer", control={"Gain 1": 1.0, "Gain 2": side_gain})
            g.link(s, f"v3_hs_{na}:In 1")
            g.link(sources[side], f"v3_hs_{na}:In 2")
            conv(f"v3_h_{na}", h_index)
            g.link(f"v3_hs_{na}:Out", f"v3_h_{na}:In")
            g.link(f"v3_h_{na}:Out", f"v3_{na}:In 4")

    return g.fade("v3_on", v.enabled, sources, out)
