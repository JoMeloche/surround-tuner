"""Live level meters: which speakers are playing, and how loud."""

from __future__ import annotations

from gi.repository import Adw, Gtk

from ...engine.meters import CLIP_DB, IN, OUT, names_list, preamp_after_clip
from ...model import CHANNEL_LABELS, CHANNELS, MODE_HEADPHONES
from ..widgets.level_feed import LevelFeed
from ..widgets.meter_bars import MeterBars
from ..widgets.speaker_map import SpeakerMap
from .base import Page

# How long stereo has to arrive on its own before we call the upmix missing.
STEREO_ONLY_S = 4.0
# After the preamp is lowered, the old level still plays for a moment and its
# peak marker takes a while to fall.
SETTLE_S = 3.0
EARS = {"FL": "Left", "FR": "Right"}


class LevelsPage(Page):
    page_id = "levels"
    page_title = "Levels"
    page_icon = "st-levels-symbolic"

    def __init__(self, ctl) -> None:
        super().__init__(ctl)
        self.view = OUT
        self._over: dict[str, float] = {}  # channel -> dB above full scale
        self._settling = 0.0
        self._stereo_for = 0.0
        self._shown: tuple | None = None

        g = Adw.PreferencesGroup(title="Live levels")
        self.group = g
        views = Gtk.Box(valign=Gtk.Align.CENTER)
        views.add_css_class("linked")
        first = None
        for view, label, tip in (
            (OUT, "To speakers", "What your speakers get, after all processing"),
            (IN, "From apps", "What apps and the TV input play, after the upmix"),
        ):
            b = Gtk.ToggleButton(label=label, tooltip_text=tip, active=view == self.view, group=first)
            b.connect("toggled", self._view_toggled, view)
            views.append(b)
            first = first or b  # the "To speakers" button
        self.out_button = first
        g.set_header_suffix(views)

        self.summary = Adw.ActionRow(title="Nothing is playing", subtitle_lines=0)
        self.summary_icon = Gtk.Image.new_from_icon_name("st-speakers-symbolic")
        self.summary.add_prefix(self.summary_icon)
        g.add(self.summary)

        self.stereo_row = Adw.ActionRow(
            title="Only stereo is arriving", subtitle_lines=0,
            subtitle="Only the front left and right get sound, so the upmix isn't reaching this app. "
                     "Close the app that's playing and open it again.",
            visible=False,
        )
        icon = Gtk.Image.new_from_icon_name("dialog-warning-symbolic")
        icon.add_css_class("warning")
        self.stereo_row.add_prefix(icon)
        g.add(self.stereo_row)

        self.clip_row = Adw.ActionRow(title="Too loud", subtitle_lines=0, visible=False)
        icon = Gtk.Image.new_from_icon_name("dialog-warning-symbolic")
        icon.add_css_class("error")
        self.clip_row.add_prefix(icon)
        ignore = Gtk.Button(label="Dismiss", valign=Gtk.Align.CENTER)
        ignore.add_css_class("flat")
        ignore.connect("clicked", lambda _b: self._clear_clip())
        self.clip_row.add_suffix(ignore)
        fix = Gtk.Button(label="Lower preamp", valign=Gtk.Align.CENTER)
        fix.add_css_class("suggested-action")
        fix.connect("clicked", lambda _b: self._fix_clip())
        self.clip_row.add_suffix(fix)
        g.add(self.clip_row)
        self.add(g)

        v = Adw.PreferencesGroup()
        self.map = SpeakerMap(lambda: self.profile, height=320, view_only=True)
        v.add(self.map)
        self.add(v)

        m = Adw.PreferencesGroup()
        self.bars = MeterBars(height=250)
        m.add(self.bars)
        self.add(m)

        self.feed = LevelFeed(ctl, self, (OUT, IN), self._frame)
        self.connect("map", lambda _w: (self._restart_hints(), self._show_view()))
        ctl.on_status(lambda _r: self._summary())
        self._show_view()

    # ---- view ----------------------------------------------------------------

    def _view_toggled(self, button, view: str) -> None:
        if button.get_active():
            self.view = view
            self._show_view()

    def _show_view(self) -> None:
        phones = self.profile.mode == MODE_HEADPHONES
        self.out_button.set_label("To headphones" if phones else "To speakers")
        ears = phones and self.view == OUT
        self.bars.show_channels(("FL", "FR") if ears else CHANNELS, EARS if ears else None)
        if self.view == IN:
            text = "What apps play, after the upmix"
        elif phones:
            text = "What your headphones get, after all processing"
        else:
            text = "What your speakers get, after all processing"
        self.group.set_description(text)
        self._frame(True, 0.0)

    def after_change(self) -> None:
        self._show_view()

    # ---- live ------------------------------------------------------------------

    def _frame(self, moved: bool, dt: float) -> None:
        out, inp = self.feed[OUT], self.feed[IN]
        self._settling = max(0.0, self._settling - dt)
        for ch, c in out.channels.items():
            if not self._settling and c.hold > max(CLIP_DB, self._over.get(ch, 0.0)):
                self._over[ch] = c.hold
                moved = True

        heard = set(inp.playing())
        stereo_only = bool(heard) and heard <= {"FL", "FR"}
        self._stereo_for = self._stereo_for + dt if stereo_only else 0.0

        if moved:
            p = self.profile
            off = {ch for ch in CHANNELS if not p.speakers[ch].enabled}
            shown = out if self.view == OUT else inp
            self.bars.levels = shown
            self.bars.off = off if self.view == OUT and p.mode != MODE_HEADPHONES else set()
            self.bars.clipped = set(self._over) if self.view == OUT else set()
            self.bars.queue_draw()
            # On headphones the graph's output is two ears, not speakers.
            self.map.levels = inp if p.mode == MODE_HEADPHONES else shown
            self.map.queue_draw()
        self._summary()

    def _summary(self) -> None:
        """Update the rows below the meters, only when something changed."""
        p = self.profile
        phones = p.mode == MODE_HEADPHONES
        levels = self.feed[IN if self.view == IN or phones else OUT]
        on = [ch for ch in CHANNELS if p.speakers[ch].enabled or self.view == IN]
        playing = [ch for ch in levels.playing() if ch in on]
        stereo_hint = self._stereo_for >= STEREO_ONLY_S and p.upmix.enabled
        state = (p.enabled, self.feed.failed, tuple(on), tuple(playing), stereo_hint,
                 tuple(self._over.items()))
        if state == self._shown:
            return
        self._shown = state

        if not p.enabled:
            title, text = "Surround Tuner is off", "Turn it on from the Overview page to see levels."
        elif self.feed.failed:
            title, text = "Can't read the levels", "Check that pw-record is installed. Trying again…"
        elif not playing:
            title, text = "Nothing is playing", "Play something and the speakers light up here."
        elif len(playing) == len(on):
            title, text = f"All {len(on)} speakers are playing", ""
        else:
            title = f"{len(playing)} of {len(on)} speakers are playing"
            silent = names_list([CHANNEL_LABELS[c].lower() for c in on if c not in playing])
            text = f"Silent: {silent}"
        self.summary.set_title(title)
        self.summary.set_subtitle(text)
        if playing:
            self.summary_icon.add_css_class("success")
        else:
            self.summary_icon.remove_css_class("success")
        self.stereo_row.set_visible(stereo_hint)

        self.clip_row.set_visible(bool(self._over))
        if self._over:
            names = EARS if phones else CHANNEL_LABELS
            who = names_list([names[c].lower() for c in CHANNELS if c in self._over]).capitalize()
            worst = max(self._over.values())
            self.clip_row.set_subtitle(
                f"{who} went {worst:.1f} dB over the limit, which can sound harsh. "
                f"A preamp of {preamp_after_clip(p.preamp_db, worst):.1f} dB keeps it clean."
            )

    def _restart_hints(self) -> None:
        self._stereo_for = 0.0
        self._over.clear()

    def _clear_clip(self) -> None:
        self._over.clear()
        for c in self.feed[OUT].channels.values():
            c.hold = c.level
        self._frame(True, 0.0)

    def _fix_clip(self) -> None:
        if not self._over:
            return
        self.profile.preamp_db = preamp_after_clip(self.profile.preamp_db, max(self._over.values()))
        self.ctl.replace_profile(self.profile)  # also updates the other pages
        self._settling = SETTLE_S
        self._clear_clip()
        self.get_root().toast(f"Preamp set to {self.profile.preamp_db:.1f} dB")
