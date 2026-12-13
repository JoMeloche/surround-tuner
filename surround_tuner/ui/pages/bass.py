from __future__ import annotations

from gi.repository import Adw

from ...dsp import biquad
from ..widgets import theme
from ..widgets.eq_curve import EqCurve
from .base import Page


class BassPage(Page):
    page_id = "bass"
    page_title = "Bass"
    page_icon = "st-bass-symbolic"

    def __init__(self, ctl) -> None:
        super().__init__(ctl)
        b = lambda: self.profile.bass  # noqa: E731

        graph = Adw.PreferencesGroup(
            title="Bass redirection",
            description="Low frequencies from small speakers are sent to the subwoofer, "
                        "through a Linkwitz-Riley crossover that sums flat.",
        )
        self.curve = EqCurve(height=220, db_min=-36, db_max=6)
        self.curve.editable = False
        graph.add(self.curve)
        self.add(graph)

        g = Adw.PreferencesGroup()
        g.add(self.switch("Redirect bass to the subwoofer", "Needs the subwoofer to be connected",
                          lambda: b().enabled, lambda v: setattr(b(), "enabled", v)))
        g.add(self.spin("Crossover", "Hz. 80 Hz suits most bookshelf speakers", 40, 250, 5, 0,
                        lambda: b().crossover_hz, lambda v: setattr(b(), "crossover_hz", v)))
        g.add(self.spin("Subwoofer level", "dB", -20, 12, 0.5, 1,
                        lambda: b().sub_level_db, lambda v: setattr(b(), "sub_level_db", v)))
        g.add(self.spin("LFE channel boost", "dB. Films use +10 dB as the reference", -10, 15, 0.5, 1,
                        lambda: b().lfe_gain_db, lambda v: setattr(b(), "lfe_gain_db", v)))
        self.add(g)
        self.after_change()

    def after_change(self) -> None:
        f = self.curve._freqs
        fc = self.profile.bass.crossover_hz
        q = biquad.BUTTERWORTH_Q
        lp = 2 * biquad.response_db(biquad.lowpass(fc, q, 48000), f, 48000)
        hp = 2 * biquad.response_db(biquad.highpass(fc, q, 48000), f, 48000)
        if self.profile.bass.enabled:
            self.curve.background_curves = [(lp, theme.WARM, "Subwoofer"), (hp, theme.ACCENT, "Speakers")]
        else:
            self.curve.background_curves = [(f * 0, theme.ACCENT, "Full range")]
        self.curve.queue_draw()
