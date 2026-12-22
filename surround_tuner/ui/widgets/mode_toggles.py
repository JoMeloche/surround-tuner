"""Big on/off buttons for the four sound modes, for the Overview page."""

from __future__ import annotations

from gi.repository import Gtk

# (attribute of Profile, icon, label)
MODES = (
    ("night", "st-night-symbolic", "Night mode"),
    ("dialogue", "st-dialogue-symbolic", "Dialogue boost"),
    ("leveling", "st-leveling-symbolic", "Volume leveling"),
    ("footsteps", "st-footsteps-symbolic", "Footstep boost"),
)


class ModeToggles(Gtk.FlowBox):
    def __init__(self, ctl) -> None:
        super().__init__(selection_mode=Gtk.SelectionMode.NONE, homogeneous=True,
                         min_children_per_line=2, max_children_per_line=4,
                         column_spacing=8, row_spacing=8)
        self.ctl = ctl
        self._loading = False
        self._buttons: dict[str, Gtk.ToggleButton] = {}
        for key, icon, label in MODES:
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
            image = Gtk.Image.new_from_icon_name(icon)
            image.set_pixel_size(24)
            box.append(image)
            box.append(Gtk.Label(label=label))
            button = Gtk.ToggleButton(child=box)
            button.add_css_class("mode-toggle")
            button.update_property([Gtk.AccessibleProperty.LABEL], [label])
            button.connect("toggled", self._toggled, key)
            self._buttons[key] = button
            child = Gtk.FlowBoxChild(child=button, focusable=False)
            self.append(child)
        # The modes can also be switched on their own page.
        self.connect("map", lambda *_a: self.sync())
        ctl.on_status(lambda _r: self.set_sensitive(ctl.engine.modes_available))
        self.sync()

    def sync(self) -> None:
        self._loading = True
        try:
            for key, button in self._buttons.items():
                button.set_active(getattr(self.ctl.profile, key).enabled)
        finally:
            self._loading = False

    def _toggled(self, button, key: str) -> None:
        if not self._loading:
            getattr(self.ctl.profile, key).enabled = button.get_active()
            self.ctl.changed()
