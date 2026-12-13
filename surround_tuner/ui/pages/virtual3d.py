"""Virtual 3D: Atmos-style height and a wider sound stage on 7.1 speakers."""

from __future__ import annotations

from typing import Callable

from gi.repository import Adw, Gtk

from ...model import MODE_HEADPHONES
from ..widgets.space_view import SpaceView
from .base import Page

# Values for (height, elevation, side_to_height, width, lift).
PRESETS: dict[str, tuple[float, float, float, float, float]] = {
    "movies": (0.6, 45.0, 0.6, 0.35, 0.35),
    "music": (0.35, 30.0, 0.3, 0.5, 0.15),
    "games": (0.5, 45.0, 0.5, 0.25, 0.0),
}
PRESET_LABELS = [("movies", "Movies"), ("music", "Music"), ("games", "Games"), ("custom", "Custom")]
ELEVATIONS = [(30.0, "Low (30°)"), (45.0, "Medium (45°)"), (60.0, "High (60°)")]


class Virtual3DPage(Page):
    page_id = "virtual3d"
    page_title = "3D Sound"
    page_icon = "st-3d-symbolic"

    def __init__(self, ctl) -> None:
        super().__init__(ctl)
        v = lambda: self.profile.virtual3d  # noqa: E731

        # ---- the room ----------------------------------------------------
        top = Adw.PreferencesGroup(
            title="Virtual 3D",
            description="Atmos-style sound from the speakers you have. Four virtual height speakers "
                        "float above the front and rear pairs, the sound stage gets wider, and voices "
                        "rise toward the screen. Dolby Atmos itself can't be decoded on Linux; this "
                        "uses open models of how the ear hears height.",
        )
        view = SpaceView(lambda: self.profile)
        top.add(view)
        self.add(top)

        main = Adw.PreferencesGroup()
        self.enable_row = self.switch("Virtual 3D", "Turning it on or off restarts the audio for a moment",
                                      lambda: v().enabled, lambda x: setattr(v(), "enabled", x))
        main.add(self.enable_row)
        self.preset_row = Adw.ComboRow(title="Preset", subtitle="A starting point; adjust below",
                                       model=Gtk.StringList.new([label for _, label in PRESET_LABELS]))
        self.preset_row.connect("notify::selected", self._preset_selected)
        self._syncs.append(self._sync_preset)
        main.add(self.preset_row)
        self.add(main)

        # ---- height ------------------------------------------------------
        height = Adw.PreferencesGroup(
            title="Height",
            description="Sound that surrounds you, rather than what's in front, is lifted above you, "
                        "like the ceiling speakers of a 7.1.4 cinema.",
        )
        height.add(self.slider("Height", "How loud the virtual height speakers are",
                               lambda: v().height, lambda x: setattr(v(), "height", x)))
        height.add(self.combo("Height position", "How high they seem. Changing it restarts the audio",
                              ELEVATIONS, lambda: v().elevation_deg,
                              lambda x: setattr(v(), "elevation_deg", x)))
        height.add(self.slider("Side speakers to height", "Lets effects from the sides fly overhead",
                               lambda: v().side_to_height, lambda x: setattr(v(), "side_to_height", x)))
        self.add(height)

        # ---- sound stage ---------------------------------------------------
        stage = Adw.PreferencesGroup(title="Sound stage")
        self.width_row = self.slider("Width", "Spreads the front and rear pairs past the speakers. "
                                     "Voices in the middle stay put",
                                     lambda: v().width, lambda x: setattr(v(), "width", x))
        stage.add(self.width_row)
        stage.add(self.slider("Lift to screen", "Raises voices and the front stage toward the middle "
                              "of the screen", lambda: v().lift, lambda x: setattr(v(), "lift", x)))
        self.add(stage)

        tips = Adw.PreferencesGroup()
        tip = Adw.ActionRow(
            title="Getting the best effect",
            subtitle="Set each speaker's distance on the Speakers page first: height and width depend "
                     "on sound from both sides reaching you at the same time. Sit in the middle, with "
                     "the front speakers at ear height.",
        )
        tip.add_prefix(Gtk.Image.new_from_icon_name("dialog-information-symbolic"))
        tips.add(tip)
        self.add(tips)

        self.view = view
        # The listening mode is set on another page; catch up when shown.
        self.connect("map", lambda *_a: self.after_change())
        self.refresh()

    # ---- rows ----------------------------------------------------------------

    def slider(self, title: str, subtitle: str, get: Callable[[], float],
               set: Callable[[float], None]) -> Adw.ActionRow:
        """A 0–100 % slider row; the value is stored as 0–1."""
        row = Adw.ActionRow(title=title, subtitle=subtitle)
        adj = Gtk.Adjustment(lower=0, upper=100, step_increment=1, page_increment=10)
        scale = Gtk.Scale(adjustment=adj, draw_value=False, hexpand=True, valign=Gtk.Align.CENTER)
        scale.set_size_request(200, -1)
        for mark in (0, 50, 100):
            scale.add_mark(mark, Gtk.PositionType.BOTTOM, None)
        value = Gtk.Label(width_chars=5, xalign=1)
        value.add_css_class("numeric")
        value.add_css_class("dim-label")
        row.add_suffix(scale)
        row.add_suffix(value)

        def changed(a) -> None:
            value.set_label(f"{a.get_value():.0f} %")
            self._commit(set, round(a.get_value()) / 100)

        adj.connect("value-changed", changed)

        def sync() -> None:
            adj.set_value(round(get() * 100))
            value.set_label(f"{adj.get_value():.0f} %")

        self._syncs.append(sync)
        sync()
        return row

    # ---- presets ---------------------------------------------------------------

    def _current_preset(self) -> str:
        v = self.profile.virtual3d
        now = (v.height, v.elevation_deg, v.side_to_height, v.width, v.lift)
        for key, values in PRESETS.items():
            if all(abs(a - b) < 1e-6 for a, b in zip(now, values)):
                return key
        return "custom"

    def _sync_preset(self) -> None:
        keys = [k for k, _ in PRESET_LABELS]
        self.preset_row.set_selected(keys.index(self._current_preset()))

    def _preset_selected(self, row, _p) -> None:
        if self._loading:
            return
        key = PRESET_LABELS[row.get_selected()][0]
        if key not in PRESETS or key == self._current_preset():
            return
        v = self.profile.virtual3d
        v.height, v.elevation_deg, v.side_to_height, v.width, v.lift = PRESETS[key]
        self.refresh()
        self.ctl.changed()

    def after_change(self) -> None:
        if not hasattr(self, "view"):  # still building the page
            return
        if not self._loading:
            self._loading = True
            try:
                self._sync_preset()
            finally:
                self._loading = False
        headphones = self.profile.mode == MODE_HEADPHONES
        self.width_row.set_sensitive(not headphones)
        self.width_row.set_subtitle(
            "Not used with headphones, which have no crosstalk to cancel" if headphones else
            "Spreads the front and rear pairs past the speakers. Voices in the middle stay put"
        )
        self.view.queue_draw()
