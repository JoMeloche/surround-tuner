import json

import numpy as np
import pytest

from surround_tuner import paths
from surround_tuner.dsp.voice import SILENCE_DB, envelope, noise_floor_db
from surround_tuner.engine import devices, host, measure, mic
from surround_tuner.engine.graph import build_graph
from surround_tuner.engine.micconfig import (
    ECHO_REFERENCE_NAME,
    ECHO_SOURCE_NAME,
    MIC_NAME,
    controls,
    echo_reference,
    mic_config,
)
from surround_tuner.engine.pwconfig import SINK_NAME, engine_config
from surround_tuner.model import MicCleanup, Profile

MIC = "alsa_input.usb-Blue_Yeti-00.analog-stereo"
PLUGIN = "/home/jo/.config/surround-tuner/plugins/mic_cleanup.so"


def _profile(**settings):
    p = Profile(output_device="x4")
    p.mic = MicCleanup(enabled=True, device=MIC, **settings)
    return p


# ---- config ------------------------------------------------------------------

def test_off_by_default():
    assert mic_config(Profile(output_device="x4"), PLUGIN) is None
    p = _profile()
    p.mic.device = None
    assert mic_config(p, PLUGIN) is None


def test_echo_is_removed_before_noise():
    text = mic_config(_profile(), PLUGIN)
    assert text.index("module-echo-cancel") < text.index("module-filter-chain")
    assert f'target.object = "{MIC}"' in text
    assert f'target.object = "{ECHO_SOURCE_NAME}"' in text
    assert f'plugin = "{PLUGIN}"' in text
    # The half-processed microphone must not show up in apps.
    assert 'media.class = "Audio/Source/Internal"' in text
    assert text.count('media.class = "Audio/Source"') == 1
    # Noise is our plugin's job here.
    assert "webrtc.noise_suppression = false" in text


def test_captures_wait_and_never_fall_back():
    text = mic_config(_profile(), PLUGIN)
    captures = text.count("target.object")
    assert captures == 3
    for prop in ("node.dont-fallback", "node.linger", "node.passive"):
        assert text.count(f"{prop} = true") == captures


def test_without_echo_the_filter_records_the_microphone():
    text = mic_config(_profile(echo=False), PLUGIN)
    assert "echo-cancel" not in text
    assert f'target.object = "{MIC}"' in text
    assert mic_config(_profile(), PLUGIN, echo_available=False) == text


def test_without_the_plugin_webrtc_does_the_work():
    text = mic_config(_profile(), None)
    assert "filter-chain" not in text
    assert "webrtc.noise_suppression = true" in text
    assert f'node.name = "{MIC_NAME}"' in text
    assert mic_config(_profile(), None, echo_available=False) is None


def test_echo_reference():
    p = _profile()
    assert echo_reference(p) == "x4"
    p.centre.device = "tv"  # neither device plays everything any more
    assert echo_reference(p) == SINK_NAME
    p.enabled = False
    assert echo_reference(p) == "x4"
    assert ECHO_REFERENCE_NAME in mic_config(p, PLUGIN)


def test_controls_follow_the_switches():
    on = controls(MicCleanup(gate=True, gain_db=99))
    assert on["voice:Noise removal"] == 0.75
    assert on["voice:Voice threshold"] == 0.5
    assert on["voice:Gain"] == 24
    off = controls(MicCleanup(noise=False, auto_level=False, low_cut=False))
    assert set(off.values()) == {0.0}


def test_the_speakers_engine_does_not_change():
    p = _profile()
    assert engine_config(p, build_graph(p)) == engine_config(
        Profile(output_device="x4"), build_graph(Profile(output_device="x4")))


def test_profile_round_trip():
    p = _profile(noise_strength=0.4, gate=True)
    assert Profile.from_dict(json.loads(json.dumps(p.to_dict()))).mic == p.mic
    assert Profile.from_dict({}).mic == MicCleanup()


# ---- room correction stays raw -------------------------------------------------

def _node(i, name, media_class="Audio/Source", **props):
    return {"id": i, "type": "PipeWire:Interface:Node",
            "info": {"state": "running", "props": {"node.name": name, "media.class": media_class, **props}}}


def test_our_microphone_is_never_offered_for_measuring_or_as_tv_input():
    dump = [_node(1, MIC), _node(2, MIC_NAME), _node(3, ECHO_SOURCE_NAME, "Audio/Source/Internal")]
    assert [s.name for s in measure.parse_sources(dump)] == [MIC]
    assert [s.name for s in devices.parse_sources(dump)] == [MIC]


# ---- status ----------------------------------------------------------------------

def _link(i, out, into):
    return {"id": i, "type": "PipeWire:Interface:Link",
            "info": {"output-node-id": out, "input-node-id": into}}


def test_recording_apps():
    dump = [
        _node(1, MIC), _node(2, MIC_NAME),
        _node(3, "discord-in", "Stream/Input/Audio", **{"application.name": "Discord"}),
        _node(4, "pw-record", "Stream/Input/Audio"),
        _node(5, "other", "Stream/Input/Audio", **{"application.name": "Elsewhere"}),
        _link(10, 2, 3), _link(11, 2, 3), _link(12, 2, 4), _link(13, 1, 5),
    ]
    assert mic.recording_apps(dump) == ["Discord", "pw-record"]


def test_parse_configured():
    text = ("Found \"default\" metadata 42\n"
            "update: id:0 key:'default.configured.audio.source' value:'{\"name\":\"real_mic\"}' "
            "type:'Spa:String:JSON'\n")
    assert mic.parse_configured(text) == "real_mic"
    assert mic.parse_configured(text, "default.audio.source") is None
    assert mic.parse_configured("") is None


# ---- engine ----------------------------------------------------------------------

class FakeHost:
    """Stands in for the host's commands, with a systemd that works."""

    def __init__(self):
        self.calls = []
        self.default = MIC
        self.running = False
        self.broken_echo = False
        self.broken_plugin = False

    def run(self, argv, timeout=10.0, input=None):
        self.calls.append(argv)
        if argv[:3] == ["systemctl", "--user", "restart"]:
            conf = paths.mic_conf_path().read_text()
            self.running = not ((self.broken_echo and "echo-cancel" in conf)
                                or (self.broken_plugin and "ladspa" in conf))
        elif argv[:3] == ["systemctl", "--user", "disable"]:
            self.running = False
        elif argv[0] == "pw-metadata" and len(argv) > 3:
            self.default = json.loads(argv[3])["name"]
        elif argv[0] == "pw-metadata":
            return host.Result(0, f"update: id:0 key:'{argv[2]}' value:'{{\"name\":\"{self.default}\"}}' type:''", "")
        return host.Result(0, "", "")

    def restarts(self):
        return sum(c[:3] == ["systemctl", "--user", "restart"] for c in self.calls)


@pytest.fixture
def fake(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    bundled = tmp_path / "bundled"
    bundled.mkdir()
    (bundled / mic.PLUGIN_FILE).write_bytes(b"v1")
    monkeypatch.setenv("SURROUND_TUNER_PLUGIN_DIR", str(bundled))
    f = FakeHost()
    monkeypatch.setattr(host, "run", f.run)
    monkeypatch.setattr(devices, "find_node_id", lambda name, *_a: 7 if f.running else None)
    monkeypatch.setattr(mic, "START_TIMEOUT_S", 0.3)
    return f


def test_apply_starts_updates_and_stops(fake):
    engine, p = mic.MicEngine(), _profile()
    assert engine.apply(p).action == "restarted"
    assert (paths.host_plugin_dir() / mic.PLUGIN_FILE).read_bytes() == b"v1"
    assert fake.default == MIC_NAME

    p.mic.noise_strength = 0.2
    assert engine.apply(p).action == "live"
    assert fake.calls[-1][:2] == ["pw-cli", "set-param"]
    assert "Noise removal" in fake.calls[-1][-1] and "Gain" not in fake.calls[-1][-1]
    p.speakers["FL"].level_db = 3  # speaker settings leave the microphone alone
    engine.apply(p)
    assert fake.restarts() == 1

    p.mic.echo = False
    assert engine.apply(p).action == "restarted"

    p.mic.enabled = False
    assert engine.apply(p).action == "stopped"
    assert not fake.running
    assert fake.default == MIC


def test_reopening_the_app_does_not_restart(fake):
    p = _profile()
    mic.MicEngine().apply(p)
    assert mic.MicEngine().apply(p).action == "live"
    assert fake.restarts() == 1


def test_a_new_plugin_version_restarts(fake, tmp_path):
    p = _profile()
    mic.MicEngine().apply(p)
    (tmp_path / "bundled" / mic.PLUGIN_FILE).write_bytes(b"v2")
    assert mic.MicEngine().apply(p).action == "restarted"
    assert (paths.host_plugin_dir() / mic.PLUGIN_FILE).read_bytes() == b"v2"


def test_the_users_own_default_is_respected(fake):
    engine, p = mic.MicEngine(), _profile()
    engine.apply(p)
    fake.default = "headset"  # picked in the system's settings
    p.mic.gain_db = 3
    engine.apply(p)
    p.mic.enabled = False
    engine.apply(p)
    assert fake.default == "headset"


def test_falls_back_when_echo_removal_is_missing(fake):
    fake.broken_echo = True
    engine, p = mic.MicEngine(), _profile()
    assert engine.apply(p).action == "restarted"
    assert not engine.echo_available
    assert engine.apply(p).action == "live"
    p.mic.enabled = False
    engine.apply(p)
    assert engine.echo_available


def test_falls_back_when_the_plugin_does_not_load(fake, tmp_path):
    fake.broken_plugin = True
    engine, p = mic.MicEngine(), _profile()
    assert engine.apply(p).action == "restarted"
    assert engine.echo_available
    assert mic.MicEngine().apply(p).action == "live"
    fake.broken_plugin = False
    (tmp_path / "bundled" / mic.PLUGIN_FILE).write_bytes(b"v2")
    assert engine.apply(p).action == "restarted"
    assert "ladspa" in paths.mic_conf_path().read_text()


def test_nothing_is_left_running_when_all_fails(fake):
    fake.broken_plugin = fake.broken_echo = True
    assert mic.MicEngine().apply(_profile()).action == "error"
    assert fake.calls[-1][:3] == ["systemctl", "--user", "disable"]
    assert fake.default == MIC


# ---- the before/after test -----------------------------------------------------------

def test_noise_floor_ignores_speech():
    rate = 48000
    x = np.random.default_rng(0).standard_normal(4 * rate) * 0.001
    x[2 * rate: 3 * rate] += np.sin(np.arange(rate) * 0.1)
    assert noise_floor_db(x, rate) == pytest.approx(-60, abs=1)
    assert noise_floor_db(np.zeros(rate), rate) == SILENCE_DB


def test_envelope():
    np.testing.assert_allclose(envelope(np.array([0.1, -0.5, 0.2, 0.3]), 2), [0.5, 0.3])
    assert len(envelope(np.zeros(0), 5)) == 5
