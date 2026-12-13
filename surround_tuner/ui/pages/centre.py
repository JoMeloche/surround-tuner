from __future__ import annotations

from gi.repository import Adw, Gtk

from .base import Page


class CentrePage(Page):
    page_id = "centre"
    page_title = "TV centre"
    page_icon = "st-tv-symbolic"

    def __init__(self, ctl) -> None:
        super().__init__(ctl)
        c = lambda: self.profile.centre  # noqa: E731

        g = Adw.PreferencesGroup(
            title="Use your TV as the centre speaker",
            description="Dialogue comes from the screen. The centre channel is sent to your TV or "
                        "monitor over HDMI or DisplayPort, and the other speakers are delayed to "
                        "match the TV's own audio delay.",
        )
        self.enable = Adw.SwitchRow(title="Play the centre on another device")
        self.enable.connect("notify::active", self._toggled)
        g.add(self.enable)

        self.device_model = Gtk.StringList()
        self.device_row = Adw.ComboRow(title="Device", subtitle="HDMI and DisplayPort outputs are listed first",
                                       model=self.device_model)
        self.device_row.connect("notify::selected", self._device_selected)
        self._names: list[str] = []
        g.add(self.device_row)

        self.latency_row = self.spin(
            "TV delay", "ms. Raise it until voices line up with the other speakers", 0, 500, 5, 0,
            lambda: c().latency_ms, lambda v: setattr(c(), "latency_ms", v),
        )
        g.add(self.latency_row)
        self.test_row = self.button_row("Check the alignment", "Pink noise on the centre",
                                        "Play", self._play, icon="media-playback-start-symbolic")
        g.add(self.test_row)
        self.add(g)

        tips = Adw.PreferencesGroup(title="Tips")
        tips.add(Adw.ActionRow(
            title="Turn on the TV's game or PC mode",
            subtitle="It lowers the TV's audio delay and keeps it steady.",
        ))
        tips.add(Adw.ActionRow(
            title="Set the distance of the centre in Speakers",
            subtitle="Use the distance from your seat to the TV.",
        ))
        self.add(tips)

        self._syncs.append(self._sync)
        ctl.on_sinks(self._fill)
        self._sync()

    def _candidates(self):
        sinks = [s for s in self.ctl.sinks if s.name != self.profile.output_device]
        return sorted(sinks, key=lambda s: (not s.is_hdmi, s.description.lower()))

    def _fill(self) -> None:
        self._loading = True
        try:
            sinks = self._candidates()
            self._names = [s.name for s in sinks]
            labels = [s.label for s in sinks]
            cur = self.profile.centre.device
            if cur and cur not in self._names:
                self._names.append(cur)
                labels.append(f"{cur} (not connected)")
            self.device_model.splice(0, self.device_model.get_n_items(), labels)
        finally:
            self._loading = False
        self._sync()

    def _sync(self) -> None:
        was = self._loading
        self._loading = True
        try:
            cur = self.profile.centre.device
            self.enable.set_active(cur is not None)
            for row in (self.device_row, self.latency_row, self.test_row):
                row.set_sensitive(cur is not None)
            if cur in self._names:
                self.device_row.set_selected(self._names.index(cur))
        finally:
            self._loading = was

    def _toggled(self, row, _p) -> None:
        if self._loading:
            return
        if row.get_active():
            if not self._names:
                self.get_root().toast("No other output device found")
                self._sync()
                return
            i = self.device_row.get_selected()
            self.profile.centre.device = self._names[i if 0 <= i < len(self._names) else 0]
        else:
            self.profile.centre.device = None
        self._sync()
        self.ctl.changed()

    def _device_selected(self, row, _p) -> None:
        if self._loading or self.profile.centre.device is None:
            return
        i = row.get_selected()
        if 0 <= i < len(self._names):
            self.profile.centre.device = self._names[i]
            self.ctl.changed()

    def _play(self) -> None:
        self.ctl.run_async(lambda: self.ctl.engine.test_tone("FC"))
