import pytest

from surround_tuner.engine.graph import XOVER_SWITCH, build_graph, crossover_steps, suggested_preamp_db
from surround_tuner.engine.pwconfig import engine_config, upmix_dropin, uses_split
from surround_tuner.engine.service import _structure_key, format_params
from surround_tuner.model import CHANNELS, EqBand, Profile


def _profile(**kw):
    p = Profile(output_device="alsa_output.usb-Creative_Sound_Blaster_X4")
    for k, v in kw.items():
        setattr(p, k, v)
    return p


def _check_links(g):
    """Every link and graph port refers to a real node, and no input port is
    fed twice (PipeWire rejects that)."""
    names = {n["name"] for n in g.nodes}
    fed = set()
    for link in g.links:
        assert link["output"].split(":")[0] in names
        node = link["input"].split(":")[0]
        assert node in names
        assert link["input"] not in fed, link
        fed.add(link["input"])
    for port in g.inputs:
        assert port.split(":")[0] in names
        assert port not in fed
        fed.add(port)
    for port in g.outputs:
        assert port.split(":")[0] in names


def test_speaker_graph_shape():
    g = build_graph(_profile())
    _check_links(g)
    assert len(g.inputs) == len(g.outputs) == 8
    # Small speakers: every main channel feeds the bass bus.
    assert sum(1 for lk in g.links if lk["input"].startswith("bus:In")) == 7


def test_large_speakers_skip_crossover():
    p = _profile()
    for ch in CHANNELS:
        p.speakers[ch].large = True
    g = build_graph(p)
    _check_links(g)
    assert not any(n["name"].startswith("hpa_") for n in g.nodes)


def test_bass_management_off():
    p = _profile()
    p.bass.enabled = False
    g = build_graph(p)
    _check_links(g)
    assert not any(n["name"] == "bass" for n in g.nodes)


def test_eq_bands_and_invert():
    p = _profile()
    p.master_eq = [EqBand(freq=100, gain_db=3), EqBand(kind="highshelf", freq=8000, gain_db=-2),
                   EqBand(enabled=False)]
    p.speakers["FR"].eq = [EqBand(freq=2000, gain_db=-4, q=2)]
    p.speakers["RL"].invert = True
    g = build_graph(p)
    _check_links(g)
    c = g.controls()
    assert c["eq_fr_0:Gain"] == -4
    assert c["meq_fl_0:Freq"] == 100
    assert any(n["name"] == "inv_rl" for n in g.nodes)
    assert not any(n["name"].startswith("meq_fl_2") for n in g.nodes)


def test_disabled_speaker_is_muted():
    p = _profile()
    p.speakers["SL"].enabled = False
    assert build_graph(p).controls()["gain_sl:Gain 1"] == 0.0


def test_live_values_dont_change_structure():
    p = _profile()
    a = build_graph(p)
    key_a = _structure_key(p, a)
    p.speakers["FL"].level_db = -5
    p.speakers["FL"].distance_m = 1.0
    b = build_graph(p)
    assert _structure_key(p, b) == key_a
    assert a.controls() != b.controls()
    p.bass.crossover_hz = 100
    c = build_graph(p)
    assert _structure_key(p, c) == key_a
    assert c.controls()["hpa_fl_1:Freq"] == c.controls()["lpb_2:Freq"] == 100
    p.speakers["FL"].large = True
    assert _structure_key(p, build_graph(p)) != key_a


def test_crossover_changes_only_the_silent_copy():
    p = _profile()
    old = build_graph(p).controls()
    p.bass.crossover_hz = 120
    p.bass.sub_level_db = 3
    new = build_graph(p).controls()
    live, playing = dict(old), "a"
    steps = crossover_steps({k: v for k, v in new.items() if old[k] != v})
    for step in steps:
        assert not any(k.startswith((f"hp{playing}_", f"lp{playing}_")) for k in step)
        live.update(step)
        playing = "b" if live[XOVER_SWITCH] else "a"
    assert live == new
    assert crossover_steps({"gain_fl:Gain 1": 0.5}) == [{"gain_fl:Gain 1": 0.5}]


def test_headphone_graph():
    p = _profile(mode="headphones")
    g = build_graph(p, "/tmp/hrir.wav")
    _check_links(g)
    assert len(g.inputs) == 8 and len(g.outputs) == 2
    assert sum(1 for n in g.nodes if n["label"] == "convolver") == 14


def test_engine_config_targets_device():
    p = _profile()
    text = engine_config(p, build_graph(p))
    assert 'target.object = "alsa_output.usb-Creative_Sound_Blaster_X4"' in text
    assert "libpipewire-module-filter-chain" in text
    assert "combine-stream" not in text


def test_tv_centre_uses_split_sink():
    p = _profile()
    p.centre.device = "alsa_output.pci-0000_01_00.1.hdmi-stereo"
    assert uses_split(p)
    text = engine_config(p, build_graph(p))
    assert "libpipewire-module-combine-stream" in text
    assert 'target.object = "surround_tuner.split"' in text
    assert '"MONO"' in text


def test_upmix_dropin():
    p = _profile()
    text = upmix_dropin(p)
    assert "channelmix.upmix = true" in text
    # PipeWire leaves the centre silent unless fc-cutoff is above 0.
    assert "channelmix.fc-cutoff = 12000" in text
    p.upmix.enabled = False
    assert upmix_dropin(p) is None


def test_format_params():
    assert format_params({"gain_fl:Gain 1": 0.5}) == '{ params = [ "gain_fl:Gain 1" 0.5 ] }'


def test_preamp_suggestion():
    p = _profile()
    assert suggested_preamp_db(p) == 0.0
    p.master_eq = [EqBand(freq=60, gain_db=4.2)]
    assert suggested_preamp_db(p) == pytest.approx(-4.5)


def test_pw_dump_with_trailing_updates():
    from surround_tuner.engine.devices import parse_dump, parse_sinks

    sink = ('{"id": 31, "type": "PipeWire:Interface:Node", "info": {"props": '
            '{"media.class": "Audio/Sink", "node.name": "x4", "audio.position": "[FL FR]"}}}')
    gone = ('{"id": 40, "type": "PipeWire:Interface:Node", "info": {"props": '
            '{"media.class": "Audio/Sink", "node.name": "old"}}}')
    text = f'[\n{sink},\n{gone}\n]\n[\n{{"id": 40, "info": null}}\n]\n'
    sinks = parse_sinks(parse_dump(text))
    assert [s.name for s in sinks] == ["x4"]
    assert sinks[0].positions == ("FL", "FR")
