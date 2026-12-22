"""Generate the PipeWire config for the cleaned-up microphone.

Like the speakers' engine this is a small ``pipewire -c mic.conf`` process of
its own, so changing a speaker setting never interrupts a voice call:

    microphone -> echo canceller -> noise removal and levelling -> virtual mic
                       ^
        what the speakers play (the monitor of the output device)

The echo canceller is WebRTC's, which ships with PipeWire. It has to come
first: it needs to hear the echo the way the room made it. The rest is our own
plugin around RNNoise (see ``plugin/mic_cleanup.c``).
"""

from __future__ import annotations

from typing import Any

from ..model import MicCleanup, Profile
from .pwconfig import SINK_NAME, _base_modules, uses_split
from .spa import dump_document

RATE = 48000
QUANTUM = 480  # 10 ms, the frame size of both processors

MIC_NAME = "surround_tuner.mic"
MIC_DESCRIPTION = "Surround Tuner Microphone"
FILTER_INPUT_NAME = "surround_tuner.mic.input"
ECHO_CAPTURE_NAME = "surround_tuner.mic.echo.capture"
ECHO_REFERENCE_NAME = "surround_tuner.mic.echo.reference"
ECHO_SOURCE_NAME = "surround_tuner.mic.echo"

PLUGIN_LABEL = "mic_cleanup"
FILTER_NODE = "voice"
LOW_CUT_HZ = 85.0


def controls(mic: MicCleanup) -> dict[str, float]:
    """The plugin's settings, keyed the way ``pw-cli set-param`` wants them."""
    values = {
        "Noise removal": min(1.0, max(0.0, mic.noise_strength)) if mic.noise else 0.0,
        "Voice threshold": min(0.95, max(0.05, mic.gate_threshold)) if mic.gate else 0.0,
        "Auto level": 1.0 if mic.auto_level else 0.0,
        "Low cut": LOW_CUT_HZ if mic.low_cut else 0.0,
        "Gain": min(24.0, max(-24.0, mic.gain_db)),
    }
    return {f"{FILTER_NODE}:{k}": v for k, v in values.items()}


def echo_reference(p: Profile) -> str | None:
    """The sink whose sound the microphone should not hear. The sound card
    itself is best, because it also carries apps that bypass Surround Tuner.
    With the centre on a TV no single device plays everything, but our own
    sink does."""
    if p.enabled and uses_split(p):
        return SINK_NAME
    return p.output_device


def _capture_from(device: str) -> dict[str, Any]:
    return {
        "target.object": device,
        # Never switch to another microphone, least of all our own output.
        "node.dont-fallback": True,
        "node.dont-move": True,
        # Wait for an unplugged or not yet ready device. Without this the
        # session manager reports an error and the module unloads for good.
        "node.linger": True,
        "state.restore-target": False,
        # Only run the real microphone while an app is recording.
        "node.passive": True,
    }


def _virtual_mic() -> dict[str, Any]:
    return {
        "node.name": MIC_NAME,
        "node.description": MIC_DESCRIPTION,
        "media.class": "Audio/Source",
        "device.icon-name": "audio-input-microphone",
    }


def _echo_module(p: Profile, reference: str, final: bool) -> dict[str, Any]:
    if final:
        source = _virtual_mic()
    else:
        # "Internal" keeps the half-processed microphone out of apps' lists.
        source = {
            "node.name": ECHO_SOURCE_NAME,
            "node.description": f"{MIC_DESCRIPTION} (echo removed)",
            "media.class": "Audio/Source/Internal",
        }
    m = p.mic
    return {
        "name": "libpipewire-module-echo-cancel",
        "args": {
            "library.name": "aec/libspa-aec-webrtc",
            "node.latency": f"{QUANTUM}/{RATE}",
            "audio.rate": RATE,
            "audio.channels": 1,
            "audio.position": ["MONO"],
            # Listen to what an existing output plays, instead of asking apps
            # to play into yet another virtual device.
            "monitor.mode": True,
            "aec.args": {
                "webrtc.high_pass_filter": True,
                # Our own plugin does these better, when there is one.
                "webrtc.noise_suppression": final and m.noise,
                "webrtc.gain_control": final and m.auto_level,
            },
            "capture.props": {
                "node.name": ECHO_CAPTURE_NAME,
                "node.description": f"{MIC_DESCRIPTION} input",
                **_capture_from(p.mic.device or ""),
            },
            "sink.props": {
                "node.name": ECHO_REFERENCE_NAME,
                "node.description": f"{MIC_DESCRIPTION} echo reference",
                "stream.capture.sink": True,
                # Left and right reach the microphone by different paths, so
                # the canceller does better when it hears them apart. A
                # surround device is mixed down to these two.
                "audio.channels": 2,
                "audio.position": ["FL", "FR"],
                **_capture_from(reference),
            },
            "source.props": source,
        },
    }


def _filter_module(p: Profile, plugin: str, source: str) -> dict[str, Any]:
    prefix = f"{FILTER_NODE}:"
    return {
        "name": "libpipewire-module-filter-chain",
        "args": {
            "node.description": MIC_DESCRIPTION,
            "media.name": MIC_DESCRIPTION,
            "audio.rate": RATE,
            "node.latency": f"{QUANTUM}/{RATE}",
            "filter.graph": {
                "nodes": [{
                    "type": "ladspa",
                    "name": FILTER_NODE,
                    "plugin": plugin,
                    "label": PLUGIN_LABEL,
                    "control": {k.removeprefix(prefix): v for k, v in controls(p.mic).items()},
                }],
            },
            "capture.props": {
                "node.name": FILTER_INPUT_NAME,
                "node.description": f"{MIC_DESCRIPTION} input",
                "audio.channels": 1,
                "audio.position": ["MONO"],
                **_capture_from(source),
            },
            "playback.props": {
                **_virtual_mic(),
                "audio.channels": 1,
                "audio.position": ["MONO"],
            },
        },
    }


def mic_config(p: Profile, plugin: str | None, echo_available: bool = True) -> str | None:
    """The config, or ``None`` when there is nothing to run. ``plugin`` is the
    path of our noise-removal plugin; without it (running from a source folder
    where it wasn't built) WebRTC's simpler noise removal stands in."""
    if not p.mic.enabled or not p.mic.device:
        return None
    modules = _base_modules()
    reference = echo_reference(p)
    use_echo = echo_available and bool(reference) and (p.mic.echo or not plugin)
    if not plugin and not use_echo:
        return None
    if use_echo:
        modules.append(_echo_module(p, reference, final=not plugin))
    if plugin:
        modules.append(_filter_module(p, plugin, ECHO_SOURCE_NAME if use_echo else p.mic.device))
    header = (
        "# Generated by Surround Tuner. Changes here are overwritten;\n"
        "# edit your settings in the app instead.\n\n"
    )
    return header + dump_document({
        "context.properties": {"log.level": 2},
        "context.spa-libs": {
            "audio.convert.*": "audioconvert/libspa-audioconvert",
            "support.*": "support/libspa-support",
        },
        "context.modules": modules,
    })
