from surround_tuner.autoswitch import AutoSwitcher
from surround_tuner.profiles import SavedProfile

FILM, TV = "app:jellyfin", "tv"


class Sim:
    """Runs the switcher the way the session does."""

    def __init__(self, rules, state=None, current="home"):
        self.rules = {k: SavedProfile(v, v) for k, v in rules.items()}
        self.s = AutoSwitcher(self.rules.get, state)
        self.current = current
        self.now = 0.0
        self.active = set()

    def run(self, seconds, go_back=True):
        for _ in range(int(seconds * 2)):
            self.now += 0.5
            target = self.s.update(self.active, self.current, self.now, 20, go_back)
            if target:
                self.current = target
        return self.current

    def pick(self, profile):
        self.current = profile
        self.s.picked(profile)


def sim(**kw):
    return Sim({FILM: "movies", TV: "ps5"}, **kw)


def test_switches_and_goes_back():
    s = sim()
    s.active = {FILM}
    assert s.run(1) == "home"
    assert s.run(2) == "movies"
    s.active = set()
    assert s.run(19) == "movies"
    assert s.run(3) == "home"


def test_stays_when_going_back_is_off():
    s = sim()
    s.active = {FILM}
    s.run(3)
    s.active = set()
    assert s.run(30, go_back=False) == "movies"


def test_short_sounds_and_pauses_are_ignored():
    s = sim()
    s.active = {FILM}
    s.run(1)
    s.active = set()
    assert s.run(5) == "home"
    s.active = {FILM}
    s.run(3)
    s.active = set()
    s.run(15)
    s.active = {FILM}
    s.run(1)
    s.active = set()
    assert s.run(15) == "movies"


def test_latest_wins_then_hands_back():
    s = sim()
    s.active = {FILM}
    s.run(3)
    s.active = {FILM, TV}
    assert s.run(3) == "ps5"
    s.active = {FILM}
    assert s.run(22) == "movies"
    s.active = set()
    assert s.run(22) == "home"


def test_earlier_one_ending_changes_nothing():
    s = sim()
    s.active = {FILM}
    s.run(3)
    s.active = {FILM, TV}
    s.run(3)
    s.active = {TV}
    assert s.run(30) == "ps5"


def test_manual_pick_stays():
    s = sim()
    s.active = {FILM}
    s.run(3)
    s.pick("music")
    assert s.run(60) == "music"
    s.active = set()
    assert s.run(60) == "music"


def test_manual_pick_yields_to_something_new():
    s = sim()
    s.active = {FILM}
    s.run(3)
    s.pick("music")
    s.active = {FILM, TV}
    assert s.run(3) == "ps5"
    s.active = set()
    assert s.run(30) == "music"


def test_other_console_on_the_same_input_still_goes_back():
    s = sim()
    s.active = {TV}
    s.run(3)
    s.rules[TV] = SavedProfile("switch", "switch")  # last used now
    s.pick("switch")
    assert s.run(30) == "switch"
    s.active = set()
    assert s.run(30) == "home"


def test_carries_on_in_another_process():
    s = sim()
    s.active = {FILM}
    s.run(3)
    s.pick("music")
    t = sim(state=s.s.state(), current="music")
    t.active = {FILM}
    assert t.run(30) == "music"
    u = Sim({FILM: "movies"}, state={"engaged": [FILM], "home": "home", "manual": False}, current="movies")
    assert u.run(10) == "movies"
    assert u.run(12) == "home"


def test_removed_trigger_ends_at_once():
    s = sim()
    s.active = {FILM}
    s.run(3)
    del s.rules[FILM]
    assert s.run(1) == "home"


def test_unknown_triggers_do_nothing():
    s = sim()
    s.active = {"app:firefox"}
    assert s.run(10) == "home"
    assert s.s.next_check(s.now, 20) is None
    assert s.s.state() == {}


def test_next_check():
    s = sim()
    s.s.update({FILM}, "home", 0.0, 20)
    assert s.s.next_check(0.5, 20) == 1.0
