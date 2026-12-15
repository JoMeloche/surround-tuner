from surround_tuner.model import Profile
from surround_tuner.ui import tray_menu as tm


def by_id(profile, autostart=False):
    return {i.id: i for i in tm.menu_items(profile, autostart)}


def test_ids_are_unique_and_not_the_root():
    items = tm.menu_items(Profile(), False)
    ids = [i.id for i in items]
    assert len(set(ids)) == len(ids)
    assert 0 not in ids


def test_checkboxes_follow_the_profile():
    p = Profile()
    for on in (True, False):
        p.enabled = p.virtual3d.enabled = p.night.enabled = on
        items = by_id(p, autostart=on)
        for item in (tm.PROCESSING, tm.VIRTUAL3D, tm.NIGHT, tm.AUTOSTART):
            assert items[item].properties()["toggle-state"] == int(on)


def test_virtual3d_needs_processing():
    p = Profile()
    p.enabled = False
    assert by_id(p)[tm.VIRTUAL3D].properties()["enabled"] is False


def test_only_checkboxes_have_a_toggle():
    items = by_id(Profile())
    assert "toggle-type" not in items[tm.OPEN].properties()
    assert items[tm.SEPARATOR_A].properties() == {"type": "separator"}
