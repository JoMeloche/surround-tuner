"""Run real audio through the microphone plugin. Needs a built plugin:
``SURROUND_TUNER_PLUGIN_DIR=_build pytest tests/test_mic_plugin.py``."""

import numpy as np
import pytest

from surround_tuner import paths
from surround_tuner.engine.mic import PLUGIN_FILE
from surround_tuner.engine.micconfig import FILTER_NODE, PLUGIN_LABEL, controls
from surround_tuner.model import MicCleanup

_dir = paths.bundled_plugin_dir()
pytestmark = pytest.mark.skipif(_dir is None or not (_dir / PLUGIN_FILE).is_file(),
                                reason="the microphone plugin isn't built")
RATE = 48000
DELAY = 1472  # 30.7 ms


@pytest.fixture(scope="module")
def plugin():
    from ladspa_host import Plugin

    return Plugin(str(_dir / PLUGIN_FILE))


def db(x):
    return 10 * np.log10(np.mean(np.square(x)) + 1e-15)


def noise(seconds, level_db, seed=0):
    return np.random.default_rng(seed).standard_normal(int(seconds * RATE)) * 10 ** (level_db / 20)


def test_names_match_the_config(plugin):
    assert plugin.label == PLUGIN_LABEL
    assert {f"{FILTER_NODE}:{p}" for p in plugin.ports[2:]} == set(controls(MicCleanup()))


def test_everything_off_only_delays(plugin):
    x = noise(1, -20)
    y = plugin.process(x, {})
    np.testing.assert_allclose(y[DELAY:], x[:-DELAY], atol=1e-4)


@pytest.mark.parametrize("strength,reduction", [(0.25, 10), (0.5, 20), (1.0, 50)])
def test_strength_sets_noise_reduction(plugin, strength, reduction):
    x = noise(4, -35)
    y = plugin.process(x, {"Noise removal": strength})
    got = db(x) - db(y[2 * RATE:])
    assert got > reduction - 1
    if strength < 1:
        assert got < reduction + 1


def test_result_does_not_depend_on_block_size(plugin):
    x = noise(1, -30)
    settings = {"Noise removal": 0.8, "Low cut": 85, "Gain": 6}
    np.testing.assert_array_equal(plugin.process(x, settings, block=64), plugin.process(x, settings, block=1024))


def test_low_cut_removes_rumble_only(plugin):
    t = np.arange(2 * RATE) / RATE
    rumble, voice = 0.1 * np.sin(2 * np.pi * 25 * t), 0.1 * np.sin(2 * np.pi * 400 * t)
    assert db(plugin.process(rumble, {"Low cut": 85})[RATE:]) < db(rumble) - 18
    assert db(plugin.process(voice, {"Low cut": 85})[RATE:]) == pytest.approx(db(voice), abs=0.2)


def test_never_clips(plugin):
    y = plugin.process(noise(2, 0), {"Gain": 24})
    assert np.abs(y).max() <= 0.8911


def test_gate_and_auto_level_ignore_noise(plugin):
    x = noise(4, -35)
    assert db(plugin.process(x, {"Voice threshold": 0.5})[2 * RATE:]) < -90
    # Turning noise up because nobody is talking would be the wrong kind of help.
    assert db(plugin.process(x, {"Auto level": 1})[2 * RATE:]) == pytest.approx(db(x), abs=0.5)


def test_survives_bad_samples(plugin):
    x = noise(1, -30)
    x[1000], x[2000] = np.nan, np.inf
    y = plugin.process(x, {"Noise removal": 1, "Auto level": 1})
    assert np.isfinite(y).all()


def test_refuses_other_sample_rates(plugin):
    with pytest.raises(RuntimeError):
        plugin.process(noise(0.1, -30), {}, rate=44100)
