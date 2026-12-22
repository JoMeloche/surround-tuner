"""The sound modes plugin, run on signals with a known right answer."""

import shutil

import numpy as np
import pytest
from dsp_host import Plugin

from surround_tuner.dsp.dynamics import night_gain_db
from surround_tuner.engine import dynamics
from surround_tuner.engine.graph import build_graph
from surround_tuner.engine.pwconfig import engine_config
from surround_tuner.engine.service import _structure_key
from surround_tuner.model import CHANNELS, Profile

RATE = 48000
DELAY = 128  # one hop of framing and three of limiter lookahead
FL, FR, FC, LFE, RL, RR, SL, SR = range(8)

needs_cc = pytest.mark.skipif(shutil.which("cc") is None, reason="needs a C compiler")


@pytest.fixture(scope="module")
def path(tmp_path_factory):
    dest = tmp_path_factory.mktemp("dsp") / "surround_tuner_dsp.so"
    assert dynamics.compile_plugin(dest)
    return str(dest)


def db(x):
    return 20 * np.log10(np.sqrt(np.mean(np.square(x, dtype=float))) + 1e-12)


def noise(seconds, level_db, lo=20.0, hi=20000.0, seed=1, rate=RATE):
    """Band-limited noise at an RMS level in dBFS."""
    n = int(seconds * rate)
    spec = np.fft.rfft(np.random.default_rng(seed).standard_normal(n))
    f = np.fft.rfftfreq(n, 1 / rate)
    spec[(f < lo) | (f > hi)] = 0
    x = np.fft.irfft(spec, n)
    return x * 10 ** (level_db / 20) / np.sqrt(np.mean(x**2))


def silence(seconds, rate=RATE):
    return np.zeros((8, int(seconds * rate)))


def tail(x, seconds=1.0):
    return x[..., -int(seconds * RATE):]


def band_db(x, lo, hi):
    spec = np.abs(np.fft.rfft(x)) ** 2
    f = np.fft.rfftfreq(len(x), 1 / RATE)
    return 10 * np.log10(spec[(f >= lo) & (f <= hi)].sum() + 1e-30)


# ---- the plugin ---------------------------------------------------------------


@needs_cc
@pytest.mark.parametrize("block", [64, 100, 1024])
def test_everything_off_is_bit_exact(path, block):
    x = np.stack([noise(1, -12, seed=c) for c in range(8)]).astype(np.float32)
    x[FL] *= 6  # over full scale: must not be limited either
    y = Plugin(path).run(x, block)
    assert np.array_equal(y[:, DELAY:], x[:, :-DELAY])


@needs_cc
def test_bypass_wins_over_every_mode(path):
    x = np.stack([noise(1, -12, seed=c) for c in range(8)]).astype(np.float32)
    p = Plugin(path).set(Bypass=1, Level=1, Night=1, Night_bass=12, Dialogue=1, Footsteps=1)
    assert np.array_equal(p.run(x)[:, DELAY:], x[:, :-DELAY])


@needs_cc
def test_ports_match_the_graph(path):
    names = Plugin(path).port_names
    assert names[:16] == [f"In {c}" for c in CHANNELS] + [f"Out {c}" for c in CHANNELS]
    assert names[16:] == list(dynamics.controls(Profile()))


@needs_cc
def test_night_mode_narrows_dynamics_and_keeps_the_image(path):
    out = {}
    for level in (-45, -26, -8):
        x = silence(3)
        x[FL], x[SR] = noise(3, level, 200, 4000), noise(3, level - 6, 200, 4000, seed=2)
        y = Plugin(path).set(Night=1, Night_strength=0.7).run(x)
        out[level] = db(tail(y[FL]))
        assert db(tail(y[FL])) - db(tail(y[SR])) == pytest.approx(6, abs=0.05)
    assert out[-8] - out[-45] < 18  # was 37 dB
    assert out[-8] > out[-26] > out[-45]


@needs_cc
@pytest.mark.parametrize("strength", [0.0, 0.5, 1.0])
def test_night_curve_matches_the_drawn_one(path, strength):
    for level in (-80, -62, -50, -36, -28, -24, -15, -6):
        x = silence(4)
        t = np.arange(x.shape[1]) / RATE
        x[SL] = np.sqrt(2) * 10 ** (level / 20) * np.sin(2 * np.pi * 1500 * t)
        y = Plugin(path).set(Night=1, Night_strength=strength).run(x)
        assert db(tail(y[SL])) - level == pytest.approx(float(night_gain_db(level, strength)), abs=0.4)


@needs_cc
def test_night_mode_explosion_does_not_bury_voices(path):
    x = silence(4)
    x[FC] = noise(4, -28, 200, 4000)
    for c in (FL, FR, SL, SR, LFE):
        x[c, 2 * RATE:] = noise(2, -12, 30, 3000, seed=c)
    y = Plugin(path).set(Night=1, Night_strength=0.7, Night_bass=6).run(x)
    voices = db(y[FC, 3 * RATE:]) - db(x[FC, 3 * RATE:])
    boom = db(y[FL, 3 * RATE:]) - db(x[FL, 3 * RATE:])
    assert boom < -8
    assert voices > -3.5  # the effects drop by about 14 dB


@needs_cc
def test_night_bass_cut_only_touches_bass(path):
    x = silence(3)
    x[FL] = noise(3, -26)
    x[LFE] = noise(3, -40, 30, 100, seed=2)
    a = Plugin(path).set(Night=1).run(x)
    b = Plugin(path).set(Night=1, Night_bass=9).run(x)
    assert band_db(tail(b[FL]), 25, 45) - band_db(tail(a[FL]), 25, 45) == pytest.approx(-8, abs=1.2)
    assert band_db(tail(b[FL]), 2000, 8000) - band_db(tail(a[FL]), 2000, 8000) == pytest.approx(0, abs=0.6)
    assert db(tail(b[LFE])) - db(tail(a[LFE])) == pytest.approx(-9, abs=0.6)


@needs_cc
@pytest.mark.parametrize("level,expected", [(-34, 9), (-28, 6), (-10, -12)])
def test_leveling_reaches_the_target(path, level, expected):
    x = silence(12)
    x[FC] = noise(12, level, 900, 1100)  # K-weighting is about 0 dB here
    y = Plugin(path).set(Level=1).run(x)
    assert db(tail(y[FC])) - level == pytest.approx(expected, abs=0.8)


@needs_cc
def test_leveling_adapts_fast_after_a_pause_and_holds_through_silence(path):
    loud, quiet = noise(10, -12, 300, 3000), noise(4, -30, 300, 3000)
    x = silence(16)
    x[FC, :10 * RATE] = loud
    x[FC, 12 * RATE:] = quiet
    y = Plugin(path).set(Level=1).run(x)
    assert abs(db(tail(y[FC], 0.5)) - db(y[FC, 9 * RATE:10 * RATE])) < 2.5


@needs_cc
def test_leveling_keeps_quiet_scenes_quiet(path):
    x = silence(16)
    x[FC] = noise(16, -22, 300, 3000)
    x[FC, 12 * RATE:] *= 10 ** (-10 / 20)
    y = Plugin(path).set(Level=1).run(x)
    drop = db(y[FC, 11 * RATE:12 * RATE]) - db(y[FC, 13 * RATE:14 * RATE])
    assert drop > 7


@needs_cc
def test_dialogue_boost_raises_voices_over_effects(path):
    x = silence(3)
    x[FC] = noise(3, -26, 200, 5000)
    x[SL] = noise(3, -30, 100, 8000, seed=2)
    y = Plugin(path).set(Dialogue=1).run(x)
    assert db(tail(y[FC])) + 26 > 5.5
    assert db(tail(y[SL])) + 30 < -4


@needs_cc
def test_dialogue_boost_leaves_effects_alone_without_speech(path):
    x = silence(3)
    x[SL] = noise(3, -20, 100, 8000)
    y = Plugin(path).set(Dialogue=1).run(x)
    assert np.allclose(y[SL, DELAY:], x[SL, :-DELAY], atol=1e-6)


@needs_cc
def test_dialogue_boost_finds_voices_in_plain_stereo(path):
    voice = noise(3, -26, 300, 3000)
    x = silence(3)
    x[FL] = x[FR] = voice
    y = Plugin(path).set(Dialogue=1).run(x)
    assert db(tail(y[FL])) + 26 > 4
    x[FR] = noise(3, -26, 300, 3000, seed=5)  # nothing in the middle
    y = Plugin(path).set(Dialogue=1).run(x)
    assert abs(db(tail(y[FL])) + 26) < 0.5


@needs_cc
def test_footsteps_come_up_and_shots_do_not(path):
    n = 3 * RATE
    steps = np.zeros(n)
    burst = noise(0.05, -44, 1500, 5000) * np.hanning(int(0.05 * RATE))
    for i in range(6):
        steps[i * RATE // 2:i * RATE // 2 + len(burst)] = burst
    x = silence(3)
    x[RL] = steps
    y = Plugin(path).set(Footsteps=1).run(x)
    gain = db(y[RL]) - db(x[RL])
    assert gain > 6
    x[RL] = noise(3, -10, 100, 8000)
    y = Plugin(path).set(Footsteps=1).run(x)
    assert db(tail(y[RL])) + 10 < 0


@needs_cc
@pytest.mark.parametrize("rate", [44100, 48000, 96000, 192000])
def test_never_clips_and_stays_finite(path, rate):
    n = 2 * rate
    rng = np.random.default_rng(3)
    x = rng.standard_normal((8, n)) * 0.3
    x[:, n // 2:] *= rng.choice([0.0, 0.1, 3.0], size=(8, n - n // 2), p=[0.5, 0.4, 0.1])
    x = np.clip(x, -1, 1)
    x[2, 1000] = np.nan
    x[3, 2000] = np.inf
    p = Plugin(path, rate).set(Level=1, Level_target=-14, Level_boost=20, Dialogue=1, Night=1,
                               Night_strength=1, Footsteps=1)
    y = p.run(x)
    assert np.isfinite(y).all()
    assert np.abs(y).max() <= 0.9661


@needs_cc
def test_switching_modes_does_not_click(path):
    t = np.arange(RATE) / RATE
    x = silence(1)
    x[FL] = x[FC] = 0.1 * np.sin(2 * np.pi * 200 * t)
    p = Plugin(path)
    a = p.run(x)
    p.set(Level=1, Dialogue=1, Night=1, Night_strength=1, Night_bass=12, Footsteps=1)
    b = p.run(x)
    p.set(Level=0, Dialogue=0, Night=0, Footsteps=0)
    c = p.run(x)
    y = np.concatenate([a, b, c], axis=1)[FC]
    # A click is a jump in the slope; the tone's own slope changes slowly.
    curvature = np.abs(np.diff(y, 2)) / np.abs(y).max()
    assert curvature[DELAY + 10:].max() < 0.004


# ---- the engine ---------------------------------------------------------------


def _engine(monkeypatch, tmp_path, starts):
    """An engine on a fake system, where ``starts(conf)`` says whether
    PipeWire accepts the config."""
    from surround_tuner import paths
    from surround_tuner.engine import service

    monkeypatch.setattr(paths, "host_config_dir", lambda: tmp_path)
    monkeypatch.setattr(service, "START_TIMEOUT_S", 0.6)
    monkeypatch.setattr(service.Engine, "_apply_upmix", lambda self, p: None)
    monkeypatch.setattr(service.Engine, "restart", lambda self: (True, ""))
    monkeypatch.setattr(service.Engine, "is_running",
                        lambda self: starts(paths.engine_conf_path().read_text()))
    return service.Engine(), paths


def test_engine_falls_back_when_the_plugin_does_not_load(monkeypatch, tmp_path):
    engine, paths = _engine(monkeypatch, tmp_path, lambda conf: "ladspa" not in conf)
    engine._plugin = "/p/x.so"
    assert engine.apply(_profile()).action == "restarted"
    assert not engine.modes_available
    assert "ladspa" not in paths.engine_conf_path().read_text()


def test_engine_keeps_a_working_plugin_and_removes_old_ones(monkeypatch, tmp_path):
    engine, paths = _engine(monkeypatch, tmp_path, lambda conf: True)
    folder = paths.plugins_dir()
    folder.mkdir(parents=True)
    old, new = folder / "surround_tuner_dsp-old.so", folder / "surround_tuner_dsp-new.so"
    old.touch()
    new.touch()
    engine._plugin = str(new)
    assert engine.apply(_profile()).action == "restarted"
    assert engine.modes_available and new.exists() and not old.exists()


def test_installed_plugin_is_copied_to_the_host(monkeypatch, tmp_path):
    monkeypatch.setattr(dynamics, "PACKAGE", tmp_path / "app")
    monkeypatch.setattr(dynamics.paths, "host_config_dir", lambda: tmp_path / "config")
    lib = tmp_path / "app" / "lib" / dynamics.LIBRARY
    lib.parent.mkdir(parents=True)
    lib.write_bytes(b"one")
    first = dynamics.ensure_plugin()
    assert first.startswith(str(tmp_path / "config")) and dynamics.ensure_plugin() == first
    lib.write_bytes(b"two")  # an app update is a new file, so the engine restarts
    assert dynamics.ensure_plugin() != first


# ---- the graph ------------------------------------------------------------------


def _profile(**kw):
    p = Profile(output_device="x4")
    for k, v in kw.items():
        setattr(p, k, v)
    return p


@pytest.mark.parametrize("mode", ["speakers", "headphones"])
def test_stage_sits_in_front_of_everything(mode):
    g = build_graph(_profile(mode=mode), "/tmp/h.wav", dsp_path="/p/x.so")
    node = next(n for n in g.nodes if n["name"] == dynamics.NODE)
    assert node["type"] == "ladspa" and node["plugin"] == "/p/x.so"
    for ch in CHANNELS:
        assert {"output": f"in_{ch.lower()}:Out", "input": f"modes:In {ch}"} in g.links
        others = [k for k in g.links if k["output"] == f"in_{ch.lower()}:Out"]
        assert len(others) == 1


def test_no_plugin_leaves_the_stage_out():
    assert not any(n["type"] == "ladspa" for n in build_graph(_profile()).nodes)


def test_modes_switch_live():
    p = _profile()
    before = _structure_key(p, build_graph(p, dsp_path="/p/x.so"))
    p.night.enabled = p.dialogue.enabled = p.leveling.enabled = p.footsteps.enabled = True
    p.night.bass_cut_db = 12
    g = build_graph(p, dsp_path="/p/x.so")
    assert _structure_key(p, g) == before
    c = g.controls()
    assert c["modes:Night"] == c["modes:Level"] == 1.0
    assert c["modes:Dialogue"] == c["modes:Footsteps"] == 0.5
    assert '"Night bass" = 12' in engine_config(p, g)


def test_modes_survive_saving(tmp_path):
    p = _profile()
    p.night.enabled = True
    p.night.strength = 0.8
    p.leveling.target_lufs = -18
    p.save(tmp_path / "p.json")
    q = Profile.load(tmp_path / "p.json")
    assert q.night == p.night and q.leveling == p.leveling
    old = p.to_dict()
    for key in ("night", "dialogue", "leveling", "footsteps"):
        del old[key]
    assert Profile.from_dict(old).night == Profile().night
