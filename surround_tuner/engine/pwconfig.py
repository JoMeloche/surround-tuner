"""Generate the PipeWire config files the engine runs from.

The engine is a small, separate ``pipewire -c engine.conf`` process (run as a
systemd user service) that hosts:

* a filter-chain that creates the **Surround Tuner** virtual 7.1 sink, and
* optionally a combine-stream sink that splits the processed 7.1 signal over
  two devices (the speakers and a TV playing the centre channel).

Running it as its own process means applying a new graph never restarts the
user's main PipeWire server.
"""

from __future__ import annotations

import math
from typing import Any

from ..model import CHANNELS, MODE_SPEAKERS, Profile
from .graph import Graph
from .spa import Raw, dump_document

SINK_NAME = "surround_tuner"
SINK_DESCRIPTION = "Surround Tuner"
OUTPUT_NAME = "surround_tuner.output"
SPLIT_NAME = "surround_tuner.split"
INPUT_NAME = "surround_tuner.input"
INPUT_CAPTURE_NAME = "surround_tuner.input.capture"
OUR_NODE_PREFIX = "surround_tuner"
INPUT_RATE = 48000


def _base_modules() -> list[dict[str, Any]]:
    return [
        {"name": "libpipewire-module-rt", "args": {"nice.level": -11},
         "flags": [Raw("ifexists"), Raw("nofail")]},
        {"name": "libpipewire-module-protocol-native"},
        {"name": "libpipewire-module-client-node"},
        {"name": "libpipewire-module-adapter"},
    ]


def _filter_chain_module(p: Profile, graph: Graph, target: str | None) -> dict[str, Any]:
    playback: dict[str, Any] = {
        "node.name": OUTPUT_NAME,
        "node.description": f"{SINK_DESCRIPTION} output",
        "node.passive": True,
        "stream.dont-remix": True,
        "audio.channels": len(graph.channels_out),
        "audio.position": list(graph.channels_out),
    }
    if target:
        playback["target.object"] = target
        playback["node.dont-reconnect"] = True
    return {
        "name": "libpipewire-module-filter-chain",
        "args": {
            "node.description": SINK_DESCRIPTION,
            "media.name": SINK_DESCRIPTION,
            "filter.graph": graph.filter_graph(),
            "capture.props": {
                "node.name": SINK_NAME,
                "node.description": SINK_DESCRIPTION,
                "media.class": "Audio/Sink",
                "audio.channels": len(graph.channels_in),
                "audio.position": list(graph.channels_in),
                "device.icon-name": "audio-speakers",
            },
            "playback.props": playback,
        },
    }


def _split_module(main_device: str, centre_device: str) -> dict[str, Any]:
    """A combine-stream sink: all channels but the centre go to the main
    device, the centre goes (as mono) to the TV."""
    rest = [c for c in CHANNELS if c != "FC"]
    return {
        "name": "libpipewire-module-combine-stream",
        "args": {
            "combine.mode": "sink",
            "node.name": SPLIT_NAME,
            "node.description": f"{SINK_DESCRIPTION} split output",
            "combine.latency-compensate": False,
            "combine.props": {
                "audio.channels": len(CHANNELS),
                "audio.position": list(CHANNELS),
                "node.passive": True,
            },
            "stream.props": {"stream.dont-remix": True},
            "stream.rules": [
                {
                    "matches": [{"media.class": "Audio/Sink", "node.name": main_device}],
                    "actions": {"create-stream": {
                        "combine.audio.position": rest,
                        "audio.position": rest,
                    }},
                },
                {
                    "matches": [{"media.class": "Audio/Sink", "node.name": centre_device}],
                    "actions": {"create-stream": {
                        "combine.audio.position": ["FC"],
                        "audio.position": ["MONO"],
                        "stream.dont-remix": False,
                    }},
                },
            ],
        },
    }


def input_quantum(latency_ms: float, rate: int = INPUT_RATE) -> int:
    """The buffer size, in frames, for an input latency. PipeWire rounds
    quanta down to a power of two, so pick the nearest one ourselves and the
    UI can show what really runs."""
    frames = max(1.0, latency_ms / 1000.0 * rate)
    q = 2 ** round(math.log2(frames))
    return int(min(8192, max(64, q)))


def uses_input(p: Profile) -> bool:
    return p.external_input.enabled and bool(p.external_input.device)


def _input_module(p: Profile) -> dict[str, Any]:
    """A loopback from the chosen capture device into the Surround Tuner sink.

    The capture side records stereo from the input (the X4's optical in only
    carries 2.0 PCM). The playback side plays it into our 7.1 sink, and its
    own channel mixer does the stereo to 7.1 upmix, with the same settings
    as the system-wide upmix, so the input goes through the full DSP chain.
    """
    ext = p.external_input
    latency = f"{input_quantum(ext.latency_ms)}/{INPUT_RATE}"
    capture: dict[str, Any] = {
        "node.name": INPUT_CAPTURE_NAME,
        "node.description": f"{SINK_DESCRIPTION} TV input",
        "target.object": ext.device,
        # Never fall back to another source (such as a webcam mic) when the
        # input is unplugged; relink when it comes back.
        # "linger" is what makes it wait: without it, WirePlumber destroys the
        # stream as soon as the input is missing.
        "node.dont-fallback": True,
        "node.linger": True,
        "node.dont-move": True,
        "node.latency": latency,
        "audio.channels": 2,
        "audio.position": ["FL", "FR"],
        "stream.dont-remix": True,
    }
    playback: dict[str, Any] = {
        "node.name": INPUT_NAME,
        "node.description": f"{SINK_DESCRIPTION} TV input",
        "media.role": "Game",
        "target.object": SINK_NAME,
        "node.dont-fallback": True,
        "node.latency": latency,
        "audio.channels": 2,
        "audio.position": ["FL", "FR"],
    }
    u = p.upmix
    if ext.upmix:
        playback.update({
            "channelmix.upmix": True,
            "channelmix.upmix-method": u.method if u.method in ("psd", "simple") else "psd",
            "channelmix.lfe-cutoff": float(u.lfe_cutoff_hz),
            "channelmix.fc-cutoff": float(u.fc_cutoff_hz),
            "channelmix.rear-delay": float(u.rear_delay_ms),
            "channelmix.stereo-widen": float(u.stereo_widen),
        })
    else:
        playback["channelmix.upmix"] = False
    return {
        "name": "libpipewire-module-loopback",
        "args": {
            "node.description": f"{SINK_DESCRIPTION} TV input",
            "audio.channels": 2,
            "audio.position": ["FL", "FR"],
            "capture.props": capture,
            "playback.props": playback,
        },
    }


def uses_split(p: Profile) -> bool:
    return (
        p.mode == MODE_SPEAKERS
        and bool(p.output_device)
        and bool(p.centre.device)
        and p.centre.device != p.output_device
        and p.speakers["FC"].enabled
    )


def engine_config(p: Profile, graph: Graph) -> str:
    modules = _base_modules()
    if uses_split(p):
        modules.append(_split_module(p.output_device, p.centre.device))
        target = SPLIT_NAME
    else:
        target = p.output_device
    modules.append(_filter_chain_module(p, graph, target))
    if uses_input(p):
        modules.append(_input_module(p))
    header = (
        "# Generated by Surround Tuner. Changes here are overwritten;\n"
        "# edit your settings in the app instead.\n\n"
    )
    return header + dump_document({
        "context.properties": {"log.level": 0},
        "context.spa-libs": {
            "audio.convert.*": "audioconvert/libspa-audioconvert",
            "support.*": "support/libspa-support",
        },
        "context.modules": modules,
    })


def upmix_dropin(p: Profile) -> str | None:
    """Drop-in for client.conf.d and pipewire-pulse.conf.d that turns on
    PipeWire's stereo-to-surround upmixing for every stream. ``None`` when
    upmixing is off (the file should then be removed)."""
    u = p.upmix
    if not u.enabled:
        return None
    props = {
        "channelmix.upmix": True,
        "channelmix.upmix-method": u.method if u.method in ("psd", "simple") else "psd",
        "channelmix.lfe-cutoff": float(u.lfe_cutoff_hz),
        "channelmix.fc-cutoff": float(u.fc_cutoff_hz),
        "channelmix.rear-delay": float(u.rear_delay_ms),
        "channelmix.stereo-widen": float(u.stereo_widen),
    }
    return (
        "# Generated by Surround Tuner: upmix stereo streams to surround.\n"
        + dump_document({"stream.properties": props})
    )
