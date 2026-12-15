"""What the tray menu shows, kept free of GTK so it can be tested on its own."""

from __future__ import annotations

from dataclasses import dataclass

from ..model import Profile

OPEN, PROCESSING, VIRTUAL3D, AUTOSTART, QUIT, NIGHT = 1, 2, 3, 4, 5, 6
SEPARATOR_A, SEPARATOR_B = 10, 11


@dataclass(frozen=True)
class Item:
    id: int
    label: str = ""
    checked: bool | None = None  # None: not a checkbox
    enabled: bool = True
    separator: bool = False

    def properties(self) -> dict[str, object]:
        """Properties as named by the com.canonical.dbusmenu protocol."""
        if self.separator:
            return {"type": "separator"}
        props: dict[str, object] = {"label": self.label, "enabled": self.enabled}
        if self.checked is not None:
            props["toggle-type"] = "checkmark"
            props["toggle-state"] = int(self.checked)
        return props


def menu_items(profile: Profile, autostart: bool) -> list[Item]:
    return [
        Item(OPEN, "Open Surround Tuner"),
        Item(SEPARATOR_A, separator=True),
        Item(PROCESSING, "Processing", checked=profile.enabled),
        Item(VIRTUAL3D, "Virtual 3D", checked=profile.virtual3d.enabled, enabled=profile.enabled),
        Item(NIGHT, "Night mode", checked=profile.night.enabled, enabled=profile.enabled),
        Item(SEPARATOR_B, separator=True),
        Item(AUTOSTART, "Show in tray at login", checked=autostart),
        Item(QUIT, "Quit (sound processing stays on)" if profile.enabled else "Quit"),
    ]


def status_text(profile: Profile) -> str:
    if not profile.enabled:
        return "Processing is off"
    extras = [name for name, on in (("Virtual 3D", profile.virtual3d.enabled),
                                    ("night mode", profile.night.enabled)) if on]
    return "Processing is on" + (f", with {' and '.join(extras)}" if extras else "")
