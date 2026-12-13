import numpy as np
import pytest

from surround_tuner.dsp import biquad, eqfit, sweep
from surround_tuner.dsp.hrir import write_wav_float
from surround_tuner.dsp.wavio import read_wav
from surround_tuner.engine import measure
from surround_tuner.model import CHANNELS, Profile

RATE = 48000
DISTANCES = {"FL": 3.0, "FR": 3.0, "FC": 2.8, "LFE": 3.0, "RL": 2.0, "RR": 2.1, "SL": 1.5, "SR": 1.6}
GAINS = {"FL": 0, "FR": -2, "FC": 1, "LFE": 0, "RL": -4, "RR": -4, "SL": -1, "SR": 0}


def _simulate(plan, signal, latency=0.137):
    """A fake room: per-speaker distance, level, a 60 Hz room mode and a
    2.5 kHz dip, all summed into one microphone."""
    n = signal.shape[1] + RATE
    size = 1 << (n - 1).bit_length()
    f = np.fft.rfftfreq(size, 1 / RATE)
    z = np.exp(-2j * np.pi * f / RATE)

    def h(c):
        return (c.b0 + c.b1 * z + c.b2 * z * z) / (c.a0 + c.a1 * z + c.a2 * z * z)

    room = h(biquad.peaking(60, 4, 8, RATE)) * h(biquad.peaking(2500, 2, -5, RATE))
    out = np.zeros(size)
    for i, ch in enumerate(CHANNELS):
        x = np.fft.rfft(signal[i], size) * room
        x *= np.exp(-2j * np.pi * f * (latency + DISTANCES[ch] / 343)) * 10 ** (GAINS[ch] / 20)
        out += np.fft.irfft(x, size)
    return out[:n] + np.random.default_rng(1).standard_normal(n) * 1e-4


@pytest.fixture(scope="module")
def results():
    plan = sweep.Plan(channels=list(CHANNELS), sweep_s=1.5, gap_s=1.0)
    signal = sweep.build_signal(plan, list(CHANNELS))
    return sweep.analyse(_simulate(plan, signal), plan)


def test_relative_arrival_gives_distance(results):
    by = {r.channel: r for r in results}
    for ch in CHANNELS:
        delta = (by[ch].arrival_s - by["SL"].arrival_s) * 343
        assert delta == pytest.approx(DISTANCES[ch] - DISTANCES["SL"], abs=0.02), ch
        assert by[ch].ok


def test_apply_sets_levels_distances_and_eq(results):
    p = Profile()
    p.bass.enabled = False
    for s in p.speakers.values():
        s.distance_m = 1.5
    room = measure.add_results(None, results, measure.load_calibration(None), True)
    assert measure.apply_to_profile(p, room) == []
    assert p.room.enabled
    assert p.speakers["RL"].distance_m == pytest.approx(2.0, abs=0.03)
    # FR was 2 dB quieter than FL, so it gets 2 dB more.
    assert p.speakers["FR"].level_db - p.speakers["FL"].level_db == pytest.approx(2.0, abs=0.5)
    # The 60 Hz room mode gets cut.
    eq = p.speakers["FL"].room_eq
    assert any(40 < b.freq < 80 and b.gain_db < -4 for b in eq)


def test_fit_flattens_response():
    grid = sweep.log_grid(24)
    resp = biquad.response_db(biquad.peaking(120, 3, 9, RATE), grid, RATE)
    resp += biquad.response_db(biquad.peaking(3000, 1.5, -4, RATE), grid, RATE)
    bands = eqfit.fit(grid, resp, options=eqfit.FitOptions(f_lo=30, f_hi=16000, max_boost_db=6))
    after = eqfit.predicted(grid, resp, bands)
    sel = (grid > 30) & (grid < 16000)
    assert np.std(after[sel]) < 0.4 * np.std(resp[sel])


def test_targets_are_zero_at_1k():
    for kind in ("flat", "house", "harman"):
        assert abs(eqfit.target_curve(np.array([1000.0]), kind)[0]) < 1.0


def test_calibration_file(tmp_path):
    cal = tmp_path / "cal.txt"
    cal.write_text('"Sens Factor =-1.2dB"\n20 -3.0\n1000 0.0\n20000 2.0\n')
    c = measure.load_calibration(str(cal))
    assert c[np.argmin(abs(measure.GRID - 1000))] == pytest.approx(0, abs=0.1)
    assert c[0] < -2


def test_room_data_roundtrip(results, tmp_path):
    room = measure.add_results(None, results, measure.load_calibration(None), True)
    room = measure.add_results(room, results, measure.load_calibration(None), False)
    assert room.positions == 2
    room.save(tmp_path / "m.json")
    back = measure.RoomData.load(tmp_path / "m.json")
    assert back.positions == 2 and len(back.channels["FL"].responses) == 2


def test_wav_roundtrip(tmp_path):
    data = np.random.default_rng(0).uniform(-1, 1, (2, 100))
    write_wav_float(tmp_path / "a.wav", data, 48000)
    back, rate = read_wav(tmp_path / "a.wav")
    assert rate == 48000 and np.allclose(back, data, atol=1e-6)


def test_graph_includes_room_eq_only_when_enabled():
    from surround_tuner.engine.graph import build_graph
    from surround_tuner.model import EqBand

    p = Profile(output_device="x")
    p.speakers["FL"].room_eq = [EqBand(freq=60, gain_db=-6, q=4)]
    assert not any(n["name"].startswith("req_") for n in build_graph(p).nodes)
    p.room.enabled = True
    assert any(n["name"] == "req_fl_0" for n in build_graph(p).nodes)
