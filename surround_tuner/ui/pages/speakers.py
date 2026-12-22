from __future__ import annotations

from gi.repository import Adw, GLib

from ...engine.meters import IN, OUT
from ...model import CHANNEL_LABELS, MODE_HEADPHONES
from ..widgets.level_feed import LevelFeed
from ..widgets.speaker_map import SpeakerMap
from .base import Page


class SpeakersPage(Page):
    page_id = "speakers"
    page_title = "Speakers"
    page_icon = "st-speakers-symbolic"

    def __init__(self, ctl) -> None:
        super().__init__(ctl)
        self.channel = "FL"

        top = Adw.PreferencesGroup(
            title="Your room",
            description="Pick a speaker to set its level, distance and polarity. "
                        "Distances set the delays so sound from every speaker arrives together.",
        )
        self.map = SpeakerMap(lambda: self.profile)
        self.map.on_selected = self._select
        top.add(self.map)
        self.add(top)

        self.group = Adw.PreferencesGroup()
        spk = lambda: self.profile.speakers[self.channel]  # noqa: E731
        self.group.add(self.switch("Connected", "Turn off speakers you don't have",
                                   lambda: spk().enabled, lambda v: setattr(spk(), "enabled", v)))
        self.size_row = self.combo(
            "Size", "Small speakers send their bass to the subwoofer",
            [(False, "Small (bass to subwoofer)"), (True, "Large (full range)")],
            lambda: spk().large, lambda v: setattr(spk(), "large", v),
        )
        self.group.add(self.size_row)
        self.group.add(self.spin("Level", "dB", -20, 12, 0.5, 1,
                                 lambda: spk().level_db, lambda v: setattr(spk(), "level_db", v)))
        self.group.add(self.spin("Distance to you", "Metres", 0.2, 15, 0.05, 2,
                                 lambda: spk().distance_m, lambda v: setattr(spk(), "distance_m", v)))
        self.group.add(self.switch("Invert polarity", "Flip the speaker's phase if bass sounds thin",
                                   lambda: spk().invert, lambda v: setattr(spk(), "invert", v)))
        self.group.add(self.button_row(
            "Test noise", "Two seconds of pink noise on this speaker only",
            "Play", self._play, icon="media-playback-start-symbolic",
        ))
        self.add(self.group)

        tips = Adw.PreferencesGroup(title="Tip")
        tips.add(Adw.ActionRow(
            title="Level matching",
            subtitle="Play the test noise on each speaker and adjust levels until they all sound "
                     "equally loud from your seat. A phone SPL meter app set to C-weighting helps.",
        ))
        self.add(tips)
        self._select("FL")
        self.feed = LevelFeed(ctl, self.map, (OUT, IN), self._frame)

    def _frame(self, moved: bool, _dt: float) -> None:
        """Speakers glow while they play."""
        if moved:
            # On headphones the graph's output is two ears, not speakers.
            self.map.levels = self.feed[IN if self.profile.mode == MODE_HEADPHONES else OUT]
            self.map.queue_draw()

    def _select(self, channel: str) -> None:
        self.channel = channel
        self.map.select(channel)
        self.group.set_title(CHANNEL_LABELS[channel])
        self.size_row.set_visible(channel != "LFE")
        self.refresh()

    def after_change(self) -> None:
        self.map.queue_draw()

    def _play(self) -> None:
        ch = self.channel
        self.ctl.run_async(lambda: self.ctl.engine.test_tone(ch))
        self.map.playing = ch
        self.map.queue_draw()

        def clear() -> bool:
            if self.map.playing == ch:
                self.map.playing = None
                self.map.queue_draw()
            return GLib.SOURCE_REMOVE

        GLib.timeout_add(2000, clear)
