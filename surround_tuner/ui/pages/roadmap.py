"""Pages for features that are planned but not built yet."""

from __future__ import annotations

from gi.repository import Adw, Gtk


class RoadmapPage(Gtk.Box):
    def __init__(self, page_id: str, title: str, icon: str, description: str, steps: list[str]) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.page_id = page_id
        self.page_title = title
        self.page_icon = icon
        status = Adw.StatusPage(title=title, description=description, icon_name=icon, vexpand=True)
        box = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        box.add_css_class("boxed-list")
        for step in steps:
            box.append(Adw.ActionRow(title=step))
        clamp = Adw.Clamp(maximum_size=480, child=box)
        status.set_child(clamp)
        self.append(status)

    def refresh(self) -> None:
        pass


def room_correction_page() -> RoadmapPage:
    return RoadmapPage(
        "room", "Room correction", "st-room-symbolic",
        "Coming next: measure your room with a microphone and correct each speaker automatically.",
        [
            "Play a sine sweep on each speaker and record it",
            "Measure level, distance and frequency response",
            "Generate correction EQ per speaker",
            "Average several listening positions",
        ],
    )


def auto_eq_page() -> RoadmapPage:
    return RoadmapPage(
        "autoeq", "Auto EQ", "st-autoeq-symbolic",
        "Coming soon: flatten your speakers or headphones from a known response.",
        [
            "Pick a target curve (flat, Harman, custom)",
            "Load a measured response or a headphone from the AutoEq database",
            "Fit EQ bands automatically",
        ],
    )
