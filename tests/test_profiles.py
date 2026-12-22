import json

import pytest

from surround_tuner.engine.graph import suggested_preamp_db
from surround_tuner.model import EqBand, Profile
from surround_tuner.profiles import (
    MAX_PROFILES,
    TEMPLATES,
    TV,
    ProfileStore,
    Trigger,
    extract_sound,
    with_sound,
)


def _store(tmp_path, profile=None):
    return ProfileStore.load(tmp_path / "profiles.json", profile or Profile())


def test_first_start_keeps_the_sound_in_use(tmp_path):
    p = Profile()
    p.virtual3d.enabled = True
    store = _store(tmp_path, p)
    assert [s.name for s in store.profiles] == ["Everyday"]
    assert store.active.sound["virtual3d"]["enabled"] is True


def test_room_and_devices_are_shared():
    old = Profile(output_device="old")
    old.speakers["FL"].distance_m = 1.0
    old.speakers["FL"].eq = [EqBand(freq=100, gain_db=-2)]
    old.virtual3d.enabled = True
    sound = extract_sound(old.to_dict())

    now = Profile(output_device="x4")
    now.speakers["FL"].distance_m = 3.0
    now.speakers["FL"].room_eq = [EqBand(freq=50, gain_db=-6)]
    now.external_input.device = "optical"
    out = with_sound(now, sound)
    assert out.virtual3d.enabled
    assert out.speakers["FL"].eq == old.speakers["FL"].eq
    assert out.speakers["FL"].distance_m == 3.0
    assert out.speakers["FL"].room_eq == now.speakers["FL"].room_eq
    assert out.output_device == "x4"
    assert out.external_input.device == "optical"


def test_saved_data_cannot_replace_the_shared_setup():
    out = with_sound(Profile(output_device="x4"), {"output_device": "evil", "bass": {"crossover_hz": 200.0,
                                                                                     "sub_level_db": 3.0}})
    assert out.output_device == "x4"
    assert out.bass.crossover_hz == 80.0
    assert out.bass.sub_level_db == 3.0


def test_edits_stay_with_their_profile(tmp_path):
    p = Profile()
    store = _store(tmp_path, p)
    everyday = store.active_id
    movies = store.new_from(p, "movies")
    p = store.activate(movies.id, p)
    assert p.virtual3d.enabled and p.name == "Movies"
    p.master_eq.append(EqBand(gain_db=-3))
    store.capture(p)
    p = store.activate(everyday, p)
    assert not p.virtual3d.enabled and p.master_eq == []
    p = store.activate(movies.id, p)
    assert len(p.master_eq) == 1


def test_templates_only_use_known_settings():
    for t in TEMPLATES.values():
        p = Profile()
        with_sound(p, t["sound"])  # loads


def test_preamp_is_lowered_after_a_new_room_measurement(tmp_path):
    p = Profile(preamp_db=0.0)
    store = _store(tmp_path, p)
    first = store.active_id
    other = store.new_from(p, name="Other")
    p = store.activate(other.id, p)
    assert p.preamp_db == 0.0
    p.speakers["FL"].speaker_eq = [EqBand(freq=1000, gain_db=6)]
    store.capture(p)
    p = store.activate(first, p)
    assert p.preamp_db == suggested_preamp_db(p) < 0


def test_save_and_load(tmp_path):
    p = Profile()
    store = _store(tmp_path, p)
    m = store.new_from(p, "movies")
    m.triggers = [TV, Trigger("app", "jellyfin", "Jellyfin")]
    store.auto.enabled = True
    store.auto.hold_s = 45
    assert store.remember_apps([("jellyfin", "Jellyfin")])
    assert not store.remember_apps([("jellyfin", "Jellyfin")])
    store.save()
    again = _store(tmp_path)
    assert again.to_dict() == store.to_dict()


def test_broken_file_is_kept(tmp_path):
    path = tmp_path / "profiles.json"
    path.write_text("{oops")
    store = _store(tmp_path)
    assert len(store.profiles) == 1
    assert (tmp_path / "profiles.json.broken").read_text() == "{oops"


def test_odd_values_are_tolerated(tmp_path):
    (tmp_path / "profiles.json").write_text(json.dumps({
        "active": "gone", "auto": {"hold_s": "x", "enabled": 1}, "recent_apps": [["a"], 3, ["b", "B"]],
        "profiles": [{"id": "a", "name": " A  b ", "icon": "nope", "sound": 3, "triggers": [{"kind": "x"}, 1]},
                     {"id": "a", "name": "twice"}, "junk"]}))
    store = _store(tmp_path)
    assert [(s.name, s.icon, s.triggers) for s in store.profiles] == [("A b", "sound", [])]
    assert store.active_id == "a"
    assert store.auto.hold_s == 20
    assert store.recent_apps == [("b", "B")]


def test_two_consoles_share_the_tv_input(tmp_path):
    p = Profile()
    store = _store(tmp_path, p)
    ps5, switch = store.new_from(p, name="PS5"), store.new_from(p, name="Switch 2")
    ps5.triggers, switch.triggers = [TV], [TV]
    store.activate(ps5.id, p, now=10)
    store.activate(switch.id, p, now=20)
    assert store.for_trigger("tv") is switch
    store.activate(ps5.id, p, now=30)
    assert store.for_trigger("tv") is ps5
    assert store.for_trigger("app:x") is None


def test_names_and_limits(tmp_path):
    p = Profile()
    store = _store(tmp_path, p)
    assert store.new_from(p, name="everyday").name == "everyday 2"
    with pytest.raises(ValueError):
        store.remove(store.active_id)
    while len(store.profiles) < MAX_PROFILES:
        store.new_from(p)
    with pytest.raises(ValueError):
        store.new_from(p)


def test_remove_restore_and_move(tmp_path):
    p = Profile()
    store = _store(tmp_path, p)
    a, b = store.new_from(p, name="A"), store.new_from(p, name="B")
    removed, index = store.remove(a.id)
    assert store.get(a.id) is None
    store.restore(removed, index)
    assert [s.name for s in store.profiles] == ["Everyday", "A", "B"]
    store.move(b.id, -1)
    store.move(b.id, -5)
    assert [s.name for s in store.profiles] == ["B", "Everyday", "A"]
