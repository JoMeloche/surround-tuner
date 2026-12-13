import numpy as np
import pytest

from surround_tuner.dsp import biquad


def test_peaking_gain_at_centre():
    c = biquad.peaking(1000, 1.0, 6.0, 48000)
    assert biquad.response_db(c, [1000], 48000)[0] == pytest.approx(6.0, abs=0.01)
    assert abs(biquad.response_db(c, [20], 48000)[0]) < 0.1


def test_shelves_reach_their_gain():
    low = biquad.lowshelf(200, -4.0, 48000)
    high = biquad.highshelf(4000, 5.0, 48000)
    assert biquad.response_db(low, [20], 48000)[0] == pytest.approx(-4.0, abs=0.1)
    assert biquad.response_db(high, [18000], 48000)[0] == pytest.approx(5.0, abs=0.2)


def test_linkwitz_riley_sums_flat():
    rate, fc = 48000, 80
    freqs = biquad.log_frequencies(200)
    w = 2 * np.pi * freqs / rate
    z = np.exp(-1j * w)

    def h(c):
        return (c.b0 + c.b1 * z + c.b2 * z * z) / (c.a0 + c.a1 * z + c.a2 * z * z)

    lp = h(biquad.lowpass(fc, biquad.BUTTERWORTH_Q, rate)) ** 2
    hp = h(biquad.highpass(fc, biquad.BUTTERWORTH_Q, rate)) ** 2
    total = 20 * np.log10(np.abs(lp + hp))
    assert np.max(np.abs(total)) < 0.01
    # -6 dB at the crossover point for each side
    assert 20 * np.log10(abs(np.interp(fc, freqs, np.abs(lp)))) == pytest.approx(-6.0, abs=0.3)


def test_out_of_range_frequency_is_identity():
    assert biquad.peaking(30000, 1.0, 6.0, 48000) == biquad.IDENTITY
