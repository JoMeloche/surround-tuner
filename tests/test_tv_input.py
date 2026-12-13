import struct

from surround_tuner.engine import devices
from surround_tuner.engine.graph import build_graph
from surround_tuner.engine.pwconfig import (
    INPUT_CAPTURE_NAME,
    INPUT_NAME,
    SINK_NAME,
    engine_config,
    input_quantum,
    uses_input,
)
from surround_tuner.engine.service import peak_dbfs
from surround_tuner.model import Profile

X4_IN = "alsa_input.usb-Creative_Technology_Ltd_Sound_Blaster_X4-00.analog-stereo"


def _profile():
    p = Profile(output_device="alsa_output.usb-Creative_Sound_Blaster_X4")
    p.external_input.enabled = True
    p.external_input.device = X4_IN
    return p


def test_input_off_by_default():
    p = Profile(output_device="x4")
    assert not uses_input(p)
    assert "module-loopback" not in engine_config(p, build_graph(p))
    # Enabled without a device does nothing either.
    p.external_input.enabled = True
    assert not uses_input(p)


def test_input_loopback_into_our_sink():
    p = _profile()
    text = engine_config(p, build_graph(p))
    assert "libpipewire-module-loopback" in text
    assert f'node.name = "{INPUT_CAPTURE_NAME}"' in text
    assert f'node.name = "{INPUT_NAME}"' in text
    assert f'target.object = "{X4_IN}"' in text
    assert f'target.object = "{SINK_NAME}"' in text
    assert "node.dont-fallback = true" in text
    assert 'node.latency = "512/48000"' in text
    # The loopback comes after the sink it plays into.
    assert text.index("module-filter-chain") < text.index("module-loopback")


def test_input_upmix_follows_profile():
    p = _profile()
    p.upmix.rear_delay_ms = 15
    text = engine_config(p, build_graph(p))
    assert "channelmix.upmix = true" in text
    assert "channelmix.rear-delay = 15" in text
    p.external_input.upmix = False
    text = engine_config(p, build_graph(p))
    assert "channelmix.upmix = false" in text


def test_input_quantum_is_power_of_two():
    assert input_quantum(10) == 512
    assert input_quantum(1) == 64
    assert input_quantum(2) == 128
    assert input_quantum(5) == 256
    assert input_quantum(1000) == 8192
    for ms in range(1, 101):
        q = input_quantum(ms)
        assert q & (q - 1) == 0


def test_profile_roundtrip_and_clamp(tmp_path):
    p = _profile()
    p.external_input.latency_ms = 20
    p.save(tmp_path / "p.json")
    assert Profile.load(tmp_path / "p.json") == p
    q = Profile.from_dict({"external_input": {"latency_ms": 0.1}})
    assert q.external_input.latency_ms == 1.0
    q = Profile.from_dict({"external_input": {"latency_ms": "junk"}})
    assert q.external_input.latency_ms == 10.0


def _node(id_, name, cls, desc, state="suspended", channels=2):
    return {"id": id_, "type": "PipeWire:Interface:Node", "info": {
        "state": state,
        "props": {"node.name": name, "media.class": cls, "node.description": desc,
                  "audio.channels": channels}}}


DUMP = [
    _node(30, "alsa_input.pci-0000_00_1f.3.analog-stereo", "Audio/Source", "Built-in Audio Analog Stereo"),
    _node(31, X4_IN, "Audio/Source", "Sound Blaster X4 Analog Stereo"),
    _node(32, "alsa_output.x4.monitor", "Audio/Source", "Monitor of X4"),
    _node(33, INPUT_CAPTURE_NAME, "Audio/Source", "ours", state="running"),
    _node(34, "alsa_output.x4", "Audio/Sink", "Sound Blaster X4", channels=8),
]


def test_parse_sources_skips_monitors_and_ours():
    names = [s.name for s in devices.parse_sources(DUMP)]
    assert names == [X4_IN, "alsa_input.pci-0000_00_1f.3.analog-stereo"]


def test_guess_prefers_digital_then_creative():
    sources = devices.parse_sources(DUMP)
    assert devices.guess_tv_input(sources).name == X4_IN
    spdif = _node(40, "alsa_input.usb-Generic.iec958-stereo", "Audio/Source", "USB Audio Digital Stereo (IEC958)")
    sources = devices.parse_sources(DUMP + [spdif])
    assert devices.guess_tv_input(sources).name == "alsa_input.usb-Generic.iec958-stereo"
    assert devices.guess_tv_input([]) is None


def test_node_state():
    assert devices.node_state(INPUT_CAPTURE_NAME, DUMP) == "running"
    assert devices.node_state("nope", DUMP) is None


def test_peak_dbfs():
    assert peak_dbfs(b"") == -120.0
    assert peak_dbfs(struct.pack("<4h", 0, 0, 0, 0)) == -120.0
    assert abs(peak_dbfs(struct.pack("<2h", 16384, -3)) - (-6.02)) < 0.01
    assert abs(peak_dbfs(struct.pack("<2h", 0, -32768))) < 1e-9
