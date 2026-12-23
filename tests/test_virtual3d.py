import numpy as np
from test_graph import _check_links, _profile

from surround_tuner.dsp import virtual3d as k
from surround_tuner.engine.graph import build_graph
from surround_tuner.engine.service import _structure_key
from surround_tuner.model import Profile


def _band_db(h, lo, hi, rate=k.RATE):
    f = np.fft.rfftfreq(8192, 1 / rate)
    mag = np.abs(np.fft.rfft(h, 8192))
    band = (f >= lo) & (f <= hi)
    return 20 * np.log10(np.sqrt(np.mean(mag[band] ** 2)))


def _v3_profile(**kw):
    p = _profile(**kw)
    p.virtual3d.enabled = True
    return p


def test_kernels_shape_and_finite():
    data = k.generate(45)
    assert data.shape == (k.N_KERNELS, k.LENGTH)
    assert np.all(np.isfinite(data))
    assert np.abs(data).max() < 2.0


def test_height_kernels_are_delayed_decorrelated_and_bright():
    data = k.generate(45)
    hl, hr = data[k.HEIGHT_FL], data[k.HEIGHT_FR]
    pre = int(k.HEIGHT_PREDELAY_S * k.RATE)
    # Nothing before the ceiling-bounce delay.
    assert np.abs(hl[:pre]).max() == 0.0
    # Left and right heights must not collapse into one phantom image.
    assert abs(np.corrcoef(hl, hr)[0, 1]) < 0.3
    # The elevation cue lives in the treble; the bass is kept out.
    assert _band_db(hl, 6000, 12000) > _band_db(hl, 500, 2000) + 2
    assert _band_db(hl, 40, 100) < _band_db(hl, 500, 2000) - 8


def test_higher_elevation_means_more_cue():
    low = k.generate(30)[k.HEIGHT_FL]
    high = k.generate(60)[k.HEIGHT_FL]
    assert not np.allclose(low, high)


def test_lift_is_flat_below_the_pinna_range():
    lift = k.generate()[k.LIFT_FC]
    assert abs(_band_db(lift, 100, 800)) < 0.5
    # Minimum phase, no delay: it mixes with the direct sound without combing.
    assert np.argmax(np.abs(lift)) < 4


def test_widen_kernel_is_the_shadowed_cross_path():
    w = k.generate()[k.WIDEN_FRONT]
    # Peaks near the interaural delay for ±30° (about 0.26 ms).
    assert 8 <= np.argmax(np.abs(w)) <= 20
    # Head shadow: the cross path is weaker in the treble than the mids.
    assert _band_db(w, 6000, 12000) < _band_db(w, 600, 1500) - 6
    # And it carries no bass.
    assert _band_db(w, 30, 80) < _band_db(w, 600, 1500) - 12


def test_kernel_file_is_cached(tmp_path):
    a = k.ensure_kernels(tmp_path, 45)
    mtime = a.stat().st_mtime_ns
    assert k.ensure_kernels(tmp_path, 45) == a
    assert a.stat().st_mtime_ns == mtime
    assert k.ensure_kernels(tmp_path, 60) != a


def test_off_by_default_and_without_kernels():
    p = _profile()
    assert not p.virtual3d.enabled
    # Off: the stage is there, but faded out.
    assert build_graph(p, "", "/tmp/v3.wav").controls()["v3_on:Add"] == 0
    assert build_graph(_v3_profile(), "", "/tmp/v3.wav").controls()["v3_on:Add"] == 1
    # Enabled but no kernel file: leave it out rather than build a broken graph.
    p.virtual3d.enabled = True
    assert not any(n["name"].startswith("v3_") for n in build_graph(p).nodes)


def test_speaker_graph_with_virtual3d():
    p = _v3_profile()
    g = build_graph(p, "", "/tmp/v3.wav")
    _check_links(g)
    assert len(g.inputs) == len(g.outputs) == 8
    convs = [n for n in g.nodes if n["label"] == "convolver"]
    # 4 height + 4 width + 3 lift.
    assert len(convs) == 11
    assert all(n["config"]["filename"] == "/tmp/v3.wav" for n in convs)
    # Every processed channel's mixer reaches the rest of its chain.
    for ch in ("fl", "fr", "fc", "rl", "rr"):
        assert any(lk["output"] == f"v3_{ch}:Out" for lk in g.links)
    # Sides and LFE pass straight through.
    assert not any(n["name"] in ("v3_sl", "v3_sr", "v3_lfe") for n in g.nodes)


def test_virtual3d_amounts_are_live_controls():
    p = _v3_profile()
    a = build_graph(p, "", "/tmp/v3.wav")
    key = _structure_key(p, a)
    p.virtual3d.height = 0.9
    p.virtual3d.width = 0.0
    p.virtual3d.lift = 0.6
    p.virtual3d.side_to_height = 0.2
    b = build_graph(p, "", "/tmp/v3.wav")
    assert _structure_key(p, b) == key
    c = b.controls()
    assert c["v3_fl:Gain 4"] == 0.9
    assert c["v3_rl:Gain 3"] == 0.0
    assert abs(c["v3_fc:Gain 1"] - 0.4) < 1e-9
    assert abs(c["v3_fc:Gain 2"] - 0.6) < 1e-9
    assert c["v3_hs_fl:Gain 2"] == 0.2
    # Switching it off is live too; another elevation is another kernel file.
    p.virtual3d.enabled = False
    assert _structure_key(p, build_graph(p, "", "/tmp/v3.wav")) == key
    assert _structure_key(p, build_graph(p, "", "/tmp/v3-60.wav")) != key


def test_headphones_get_height_but_no_width():
    p = _v3_profile(mode="headphones")
    g = build_graph(p, "/tmp/hrir.wav", "/tmp/v3.wav")
    _check_links(g)
    names = {n["name"] for n in g.nodes}
    assert "v3_h_fl" in names and "v3_lift_fc" in names
    assert not any(n.startswith("v3_w_") for n in names)
    assert len(g.outputs) == 2


def test_profile_roundtrip():
    p = Profile()
    p.virtual3d.enabled = True
    p.virtual3d.elevation_deg = 60
    q = Profile.from_dict(p.to_dict())
    assert q.virtual3d.enabled and q.virtual3d.elevation_deg == 60
    # Older profile files without the section still load.
    d = p.to_dict()
    del d["virtual3d"]
    assert not Profile.from_dict(d).virtual3d.enabled
