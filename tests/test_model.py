from surround_tuner.model import EqBand, Profile


def test_roundtrip(tmp_path):
    p = Profile()
    p.speakers["FL"].eq.append(EqBand(kind="highshelf", freq=8000, gain_db=-2))
    p.centre.device = "alsa_output.hdmi"
    p.save(tmp_path / "p.json")
    q = Profile.load(tmp_path / "p.json")
    assert q == p


def test_tolerates_unknown_and_missing_keys():
    p = Profile.from_dict({"mode": "nonsense", "future_key": 1, "speakers": {"FL": {"level_db": 2, "x": 1}}})
    assert p.mode == "speakers"
    assert p.speakers["FL"].level_db == 2
    assert p.speakers["FR"].level_db == 0


def test_bad_file_gives_defaults(tmp_path):
    (tmp_path / "p.json").write_text("{not json")
    assert Profile.load(tmp_path / "p.json") == Profile()


def test_delays_align_to_farthest_speaker():
    p = Profile()
    for s in p.speakers.values():
        s.distance_m = 3.0
    p.speakers["SL"].distance_m = 1.285
    d = p.channel_delays_s()
    assert d["FL"] == 0
    assert d["SL"] * 1000 == __import__("pytest").approx(5.0, abs=0.01)


def test_tv_latency_delays_everything_but_centre():
    p = Profile()
    for s in p.speakers.values():
        s.distance_m = 3.0
    p.centre.device = "tv"
    p.centre.latency_ms = 40
    d = p.channel_delays_s()
    assert d["FC"] == 0
    assert d["FL"] == __import__("pytest").approx(0.040)
