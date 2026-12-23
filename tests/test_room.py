import json

import numpy as np
import pytest

from surround_tuner.dsp import biquad, eqfit, sweep
from surround_tuner.dsp.hrir import write_wav_float
from surround_tuner.dsp.wavio import read_wav
from surround_tuner.engine import measure
from surround_tuner.engine.graph import build_graph
from surround_tuner.model import CHANNELS, MAIN_CHANNELS, MODE_HEADPHONES, EqBand, Profile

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


# ---- Auto EQ (speaker correction) and room correction together --------------

# The simulated room has a 2.5 kHz dip of 5 dB. Say the speaker's own
# response file showed the same dip, so Auto EQ boosts it.
SPEAKER_FIX = [EqBand(freq=2500, q=2, gain_db=5)]


@pytest.fixture
def setup(results):
    p = Profile()
    p.bass.enabled = False
    p.room.max_boost_db = 6
    # As if measured with a calibrated mic, so room EQ may work above the
    # handover.
    room = measure.add_results(None, results, measure.load_calibration(None), True, calibrated=True)
    measure.apply_to_profile(p, room)
    return p, room


def _boosts_above(bands, f):
    return [b for b in bands if b.freq > f and b.gain_db > 0.5]


def test_room_alone_corrects_the_dip(setup):
    p, _ = setup
    assert _boosts_above(p.speakers["FL"].room_eq, 1000)


def test_room_eq_refits_on_top_of_speaker_eq(setup):
    p, room = setup
    measure.set_speaker_eq(p, room, ["FL"], SPEAKER_FIX, "speaker.frd")
    fl = p.speakers["FL"]
    assert fl.speaker_eq_source == "speaker.frd"
    # Room EQ no longer touches the dip (no double boost) and keeps the
    # room mode at 60 Hz.
    assert all(b.freq <= p.room.handover_hz * 1.2 for b in fl.room_eq)
    assert any(40 < b.freq < 80 and b.gain_db < -4 for b in fl.room_eq)
    c = measure.correction_for(p, room, "FL")
    band = (measure.GRID > 2000) & (measure.GRID < 3200)
    assert abs(float(np.mean(c.corrected[band] - c.target[band]))) < 1.5
    # Other speakers are untouched.
    assert _boosts_above(p.speakers["FR"].room_eq, 1000)


def test_speaker_eq_keeps_levels_matched(setup):
    p, room = setup
    before = p.speakers["FL"].level_db
    loud = [EqBand(freq=1000, q=0.5, gain_db=4)]
    measure.set_speaker_eq(p, room, ["FL"], loud, "x")
    shift = measure.level_shift_db("FL", [], loud)
    assert shift > 2
    assert p.speakers["FL"].level_db == pytest.approx(before - shift, abs=0.5)
    # Removing it brings the level back.
    measure.set_speaker_eq(p, room, ["FL"], [], "")
    assert p.speakers["FL"].level_db == pytest.approx(before, abs=0.5)
    assert p.speakers["FL"].speaker_eq == [] and p.speakers["FL"].speaker_eq_source == ""


def test_remeasuring_accounts_for_speaker_eq(results):
    p = Profile()
    p.bass.enabled = False
    loud = [EqBand(freq=1000, q=0.5, gain_db=4)]
    p.speakers["FL"].speaker_eq = loud
    room = measure.add_results(None, results, measure.load_calibration(None), True)
    measure.apply_to_profile(p, room)
    # FR was 2 dB quieter than FL in the room, and FL now gets ~4 dB more
    # from its speaker EQ, so FL must be turned down to match.
    diff = p.speakers["FR"].level_db - p.speakers["FL"].level_db
    assert diff == pytest.approx(2.0 + measure.level_shift_db("FL", [], loud), abs=0.6)


def test_graph_places_speaker_and_headphone_eq():
    p = Profile(output_device="x")
    p.speakers["FL"].speaker_eq = list(SPEAKER_FIX)
    p.headphones.eq = [EqBand(freq=100, gain_db=2)]
    names = [n["name"] for n in build_graph(p).nodes]
    assert "seq_fl_0" in names
    assert not any(n.startswith("heq_") for n in names)
    p.mode = MODE_HEADPHONES
    names = [n["name"] for n in build_graph(p, hrir_path="/x.wav").nodes]
    assert "heq_l_0" in names and "heq_r_0" in names


def test_profile_round_trip_keeps_corrections():
    p = Profile()
    for ch in MAIN_CHANNELS:
        p.speakers[ch].speaker_eq = list(SPEAKER_FIX)
        p.speakers[ch].speaker_eq_source = "s.frd"
    p.headphones.eq = [EqBand(freq=100, gain_db=2)]
    p.headphones.eq_name = "HD 600"
    p.room.handover_hz = 300
    q = Profile.from_dict(p.to_dict())
    assert q.speakers["SR"].speaker_eq[0].freq == 2500
    assert q.speakers["SR"].speaker_eq_source == "s.frd"
    assert isinstance(q.headphones.eq[0], EqBand) and q.headphones.eq_name == "HD 600"
    assert q.room.handover_hz == 300


# ---- fit range and alignment ------------------------------------------------

def test_uncalibrated_mic_keeps_room_eq_below_handover(results):
    p = Profile()
    p.bass.enabled = False
    p.room.max_boost_db = 6
    room = measure.add_results(None, results, measure.load_calibration(None), True)
    assert not room.calibrated
    measure.apply_to_profile(p, room)
    eq = p.speakers["FL"].room_eq
    assert eq and all(b.freq <= p.room.handover_hz * 1.2 for b in eq)
    # The 60 Hz room mode is still fixed.
    assert any(40 < b.freq < 80 and b.gain_db < -4 for b in eq)


def test_calibration_status_is_saved(results, tmp_path):
    cal = measure.load_calibration(None)
    room = measure.add_results(None, results, cal, True, calibrated=True)
    room.save(tmp_path / "m.json")
    assert measure.RoomData.load(tmp_path / "m.json").calibrated
    # One uncalibrated position makes the whole average uncalibrated.
    room = measure.add_results(room, results, cal, False, calibrated=False)
    assert not room.calibrated
    # Measurements saved before this was recorded count as uncalibrated.
    data = json.loads((tmp_path / "m.json").read_text())
    del data["calibrated"]
    (tmp_path / "m.json").write_text(json.dumps(data))
    assert not measure.RoomData.load(tmp_path / "m.json").calibrated


def test_small_speakers_are_corrected_from_the_crossover():
    p = Profile()
    p.bass.enabled = True
    p.bass.crossover_hz = 100
    p.speakers["FL"].large = False
    assert measure.fit_options(p, "FL", calibrated=True).f_lo == 100
    p.speakers["FL"].large = True
    assert measure.fit_options(p, "FL", calibrated=True).f_lo == 30


def test_roll_off_does_not_turn_the_fit_into_cuts():
    """A small speaker falling 30 dB at the bottom of the range must not make
    the rest look too loud: a flat response stays (nearly) uncorrected."""
    grid = sweep.log_grid(48)
    resp = -30.0 / (1 + (grid / 150.0) ** 4)          # steep roll-off below 150 Hz
    resp += biquad.response_db(biquad.peaking(300, 4, 6, RATE), grid, RATE)
    opt = eqfit.FitOptions(f_lo=100, f_hi=500, max_boost_db=2.5)
    bands = eqfit.fit(grid, resp, options=opt)
    # The 300 Hz peak is cut by about its height ...
    assert any(250 < b.freq < 360 and -8 < b.gain_db < -4 for b in bands)
    # ... and the flat part around it is left alone.
    after = eqfit.predicted(grid, resp, bands)
    flat = (grid > 400) & (grid < 500)
    assert abs(float(np.mean(after[flat]))) < 1.0


# ---- fit quality ----------------------------------------------------------

def _ragged(grid):
    """A room-like response: two modes, a cancellation dip and a comb of
    narrow reflections above 300 Hz."""
    r = biquad.response_db(biquad.peaking(70, 5, 9, RATE), grid, RATE)
    r += biquad.response_db(biquad.peaking(180, 4, 6, RATE), grid, RATE)
    r += biquad.response_db(biquad.peaking(120, 6, -15, RATE), grid, RATE)
    r += np.where(grid > 300, 3 * np.sin(np.log2(grid) * 2 * np.pi * 8), 0)
    return r


def test_total_eq_stays_within_the_limits():
    grid = measure.GRID
    opt = eqfit.FitOptions(f_lo=30, f_hi=2000, max_boost_db=2.5, max_q_high=3, high_from_hz=300)
    bands = eqfit.fit(grid, -_ragged(grid) - 8 * (grid > 500), options=opt)
    eq = measure.speaker_eq_db(bands)
    sel = (grid >= 30) & (grid <= 2000)
    assert eq[sel].max() <= 2.5 + 0.3
    assert eq[sel].min() >= -12 - 0.3


def test_bands_are_not_stacked_or_fighting():
    grid = measure.GRID
    opt = eqfit.FitOptions(f_lo=30, f_hi=2000, max_boost_db=2.5, max_q_high=3, high_from_hz=300)
    bands = eqfit.fit(grid, _ragged(grid), options=opt)
    for i, a in enumerate(bands):
        for b in bands[i + 1:]:
            octaves = abs(np.log2(a.freq / b.freq))
            if a.gain_db * b.gain_db > 0:
                assert octaves >= 1 / 12, (a, b)
    assert eqfit._fighting(bands) < 3
    # Broad above the transition, precise for the room modes below it.
    assert all(b.q <= 3.0 for b in bands if b.freq > 300)
    assert any(60 < b.freq < 80 and b.gain_db < -6 and b.q > 3 for b in bands)


def test_fit_view_keeps_bass_detail_and_smooths_the_rest():
    grid = measure.GRID
    r = _ragged(grid)
    v = measure.fit_view(r)
    bass = grid < measure.TRANSITION_HZ
    assert np.allclose(v[bass], r[bass])
    high = grid > 1000
    assert np.std(v[high]) < 0.5 * np.std(r[high])


def _room_with_roll_off(f3: float) -> measure.RoomData:
    grid = measure.GRID
    room = measure.RoomData()
    for ch in CHANNELS:
        if ch == "LFE":
            r = -40 * (grid > 300)
        else:  # 4th-order roll-off: -3 dB at f3, -10 dB at 0.76 x f3
            r = -10 * np.log10(1 + (f3 / grid) ** 8)
        room.channels[ch] = measure.ChannelData(0.01, 0.0, 60.0, [list(r)])
    room.positions = 1
    return room


def test_crossover_suggestion_follows_the_speakers():
    p = Profile()
    p.bass.enabled = True
    assert measure.suggested_crossover(p, _room_with_roll_off(100)) == 80    # -10 dB at 76 Hz
    assert measure.suggested_crossover(p, _room_with_roll_off(220)) == 180   # -10 dB at 167 Hz
    # Large speakers handle their own bass; nothing to suggest.
    for s in p.speakers.values():
        s.large = True
    assert measure.suggested_crossover(p, _room_with_roll_off(220)) is None
    p.bass.enabled = False
    assert measure.suggested_crossover(p, _room_with_roll_off(220)) is None
