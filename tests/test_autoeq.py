import numpy as np
import pytest

from surround_tuner.autoeq import database, parse
from surround_tuner.autoeq.fit import autoeq_from_response
from surround_tuner.dsp import biquad, eqfit

REW = """* Measurement data measured by REW V5.20
* Source: Umik-1, 7.1 front left
Freq(Hz) SPL(dB) Phase(degrees)
20.000 70.1 10.0
100.000 75.3 5.0
1000.000 72.0 0.0
10000.000 69.5 -20.0
"""

AUTOEQ_CSV = """frequency,raw,error,smoothed
20.00,4.5,1.0,4.4
1000.00,0.0,0.0,0.0
20000.00,-8.0,2.0,-7.9
"""

FRD_SEMICOLON = "20;1.0;0\n200;3.0;0\n2000;-1.0;0\n"

PARAMETRIC = """Preamp: -6.3 dB
Filter 1: ON LSC Fc 105 Hz Gain 6.5 dB Q 0.70
Filter 2: ON PK Fc 125 Hz Gain -2.7 dB Q 0.55
Filter 3: ON HSC Fc 10000 Hz Gain -3.1 dB Q 0.70
"""

INDEX = """# Index
- [Sennheiser HD 600](./oratory1990/over-ear/Sennheiser%20HD%20600) by oratory1990
- [Sennheiser HD 600](./crinacle/GRAS%2043AG-7%20over-ear/Sennheiser%20HD%20600) by crinacle on GRAS 43AG-7
- [1MORE Aero (ANC Off)](./HypetheSonics/GRAS%20RA0045%20in-ear/1MORE%20Aero%20(ANC%20Off)) by HypetheSonics
- [Sennheiser HD 650](./oratory1990/over-ear/Sennheiser%20HD%20650) by oratory1990
"""


def test_parse_rew_export():
    f, v = parse.parse_text(REW)
    assert list(f) == [20, 100, 1000, 10000]
    assert v[1] == 75.3


def test_parse_autoeq_csv_uses_raw_column():
    f, v = parse.parse_text(AUTOEQ_CSV)
    assert list(v) == [4.5, 0.0, -8.0]


def test_parse_semicolons_and_grid():
    f, v = parse.parse_text(FRD_SEMICOLON)
    g = parse.to_grid(f, v)
    assert len(g) == len(parse.GRID)
    assert g[0] == pytest.approx(1.0)  # flat below the file's range
    assert g[-1] == pytest.approx(-1.0)  # and above it


def test_parse_rejects_garbage():
    with pytest.raises(ValueError):
        parse.parse_text("hello\nworld\n")


def test_parametric_eq():
    bands, preamp = database.parse_parametric_eq(PARAMETRIC)
    assert preamp == -6.3
    assert [b.kind for b in bands] == ["lowshelf", "peaking", "highshelf"]
    assert bands[1].freq == 125 and bands[1].gain_db == -2.7 and bands[1].q == 0.55


def test_index_and_search():
    index = database.parse_index(INDEX)
    assert len(index) == 4
    hits = database.search(index, "hd 600")
    assert [h.source for h in hits] == ["oratory1990", "crinacle on GRAS 43AG-7"]
    aero = database.search(index, "aero")[0]
    assert aero.eq_url.endswith("1MORE%20Aero%20%28ANC%20Off%29%20ParametricEQ.txt")


def test_fit_improves_response():
    grid = parse.GRID
    response = biquad.response_db(biquad.peaking(3000, 2, 6, 48000), grid, 48000) \
        + biquad.response_db(biquad.lowshelf(80, -5, 48000), grid, 48000)
    bands, preamp = autoeq_from_response(grid, response, "flat")
    after = eqfit.predicted(grid, response, bands)
    sel = (grid > 20) & (grid < 16000)

    def rms(x):
        return np.sqrt(np.mean((x[sel] - x[sel].mean()) ** 2))

    assert rms(after) < rms(response) / 2
    assert preamp <= 0
