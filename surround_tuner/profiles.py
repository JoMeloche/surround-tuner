"""Saved profiles: named sounds such as Movies, Console or Music.

The settings in use always live in one ``Profile`` (``profile.json``), which is
all the engine knows about. A *saved profile* holds only the part of it that
describes how things should **sound**. Everything that describes the room and
the hardware (speaker distances and levels, room correction, sound card, TV
input) is shared by all profiles, so measuring the room again improves every
profile at once. Night mode is shared too: it belongs to the time of day, not
to what is playing.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from .model import Profile

# What a saved profile holds, as paths into ``Profile.to_dict()``. ``*`` means
# every key. Paths the current version doesn't have are skipped, and anything
# not listed here is shared between profiles.
SOUND_PATHS: tuple[str, ...] = (
    "preamp_db",
    "master_eq",
    "speakers.*.eq",
    "bass.lfe_gain_db",
    "bass.sub_level_db",
    "upmix",
    "virtual3d",
    "headphones.hrir",
    "headphones.room",
    "headphones.lfe_gain_db",
    "dialogue",
    "leveling",
    "footsteps",
)

ICONS: tuple[tuple[str, str], ...] = (
    ("sound", "Everyday"),
    ("movie", "Movies"),
    ("game", "Games"),
    ("music", "Music"),
    ("tv", "TV"),
    ("voice", "Voice"),
    ("night", "Night"),
    ("star", "Favourite"),
)
ICON_KEYS = tuple(k for k, _ in ICONS)

TRIGGER_APP = "app"
TRIGGER_TV = "tv"
TRIGGER_KINDS = (TRIGGER_APP, TRIGGER_TV)

MAX_PROFILES = 24
MAX_NAME = 40
MAX_RECENT_APPS = 12
HOLD_MIN_S = 2.0
HOLD_MAX_S = 300.0


# ---- picking the sound settings out of a profile ------------------------------

def extract_sound(data: dict[str, Any]) -> dict[str, Any]:
    """The part of ``Profile.to_dict()`` that a saved profile holds."""
    out: dict[str, Any] = {}

    def walk(src: Any, dst: dict[str, Any], parts: list[str]) -> None:
        if not isinstance(src, dict):
            return
        head, rest = parts[0], parts[1:]
        for key in (list(src) if head == "*" else [head]):
            if key not in src:
                continue
            if not rest:
                dst[key] = copy.deepcopy(src[key])
            elif isinstance(src[key], dict):
                walk(src[key], dst.setdefault(key, {}), rest)

    for path in SOUND_PATHS:
        walk(data, out, path.split("."))
    return out


def _merge(base: dict[str, Any], extra: dict[str, Any]) -> dict[str, Any]:
    out = dict(base)
    for key, value in extra.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


def with_sound(profile: Profile, sound: dict[str, Any]) -> Profile:
    """A copy of ``profile`` with a saved profile's sound on top. The saved
    data is filtered again, so a hand-edited file can't replace the shared
    setup."""
    return Profile.from_dict(_merge(profile.to_dict(), extract_sound(sound)))


def calibration_key(profile: Profile) -> str:
    """Changes when the shared speaker corrections change."""
    data = profile.to_dict()
    shared = {
        "room": data["room"]["enabled"],
        "speakers": {ch: {k: s[k] for k in ("enabled", "level_db", "room_eq", "speaker_eq")}
                     for ch, s in data["speakers"].items()},
    }
    return hashlib.sha256(json.dumps(shared, sort_keys=True).encode()).hexdigest()[:16]


# ---- saved profiles -------------------------------------------------------------

@dataclass(frozen=True)
class Trigger:
    """Something that switches to a profile when it starts: an app that plays
    sound, or the TV input."""

    kind: str
    app: str = ""  # normalised app id, for TRIGGER_APP
    label: str = ""

    @property
    def key(self) -> str:
        return f"{self.kind}:{self.app}" if self.kind == TRIGGER_APP else self.kind

    @property
    def title(self) -> str:
        return "TV input" if self.kind == TRIGGER_TV else (self.label or self.app)

    @classmethod
    def from_dict(cls, data: Any) -> "Trigger | None":
        if not isinstance(data, dict) or data.get("kind") not in TRIGGER_KINDS:
            return None
        if data["kind"] == TRIGGER_TV:
            return cls(TRIGGER_TV)
        app = str(data.get("app") or "").strip().lower()
        return cls(TRIGGER_APP, app, str(data.get("label") or app)) if app else None


TV = Trigger(TRIGGER_TV)


@dataclass
class SavedProfile:
    id: str
    name: str
    icon: str = "sound"
    sound: dict[str, Any] = field(default_factory=dict)
    triggers: list[Trigger] = field(default_factory=list)
    last_used: float = 0.0
    # The speaker correction this profile's preamp was set with.
    calibration: str = ""

    @classmethod
    def from_dict(cls, data: Any) -> "SavedProfile | None":
        if not isinstance(data, dict) or not data.get("id"):
            return None
        sound = data.get("sound")
        icon = data.get("icon")
        try:
            last_used = float(data.get("last_used") or 0)
        except (TypeError, ValueError):
            last_used = 0.0
        triggers = data.get("triggers")
        return cls(
            id=str(data["id"]),
            name=clean_name(str(data.get("name") or "")) or "Profile",
            icon=icon if icon in ICON_KEYS else "sound",
            sound=sound if isinstance(sound, dict) else {},
            triggers=[t for t in map(Trigger.from_dict, triggers if isinstance(triggers, list) else []) if t],
            last_used=last_used,
            calibration=str(data.get("calibration") or ""),
        )


@dataclass
class AutoSettings:
    enabled: bool = False
    # Go back to the profile that was in use when nothing is playing any more.
    go_back: bool = True
    # How long an app or the TV must be quiet before it counts as stopped.
    hold_s: float = 20.0

    @classmethod
    def from_dict(cls, data: Any) -> "AutoSettings":
        out = cls()
        if isinstance(data, dict):
            out.enabled = bool(data.get("enabled", out.enabled))
            out.go_back = bool(data.get("go_back", out.go_back))
            try:
                out.hold_s = min(HOLD_MAX_S, max(HOLD_MIN_S, float(data.get("hold_s", out.hold_s))))
            except (TypeError, ValueError):
                pass
        return out


def clean_name(name: str) -> str:
    return " ".join(name.split())[:MAX_NAME].strip()


# Starting points for new profiles. Each only changes what it names; the rest
# comes from the sound in use.
TEMPLATES: dict[str, dict[str, Any]] = {
    "movies": {
        "name": "Movies", "icon": "movie",
        "sound": {
            "virtual3d": {"enabled": True, "height": 0.6, "elevation_deg": 45.0, "side_to_height": 0.6,
                          "width": 0.35, "lift": 0.35},
            "dialogue": {"enabled": True},
        },
    },
    "games": {
        "name": "Games", "icon": "game",
        "sound": {
            "virtual3d": {"enabled": True, "height": 0.5, "elevation_deg": 45.0, "side_to_height": 0.5,
                          "width": 0.25, "lift": 0.0},
            "dialogue": {"enabled": False},
        },
    },
    "music": {
        "name": "Music", "icon": "music",
        "sound": {
            "virtual3d": {"enabled": False},
            "dialogue": {"enabled": False},
            "leveling": {"enabled": False},
            "footsteps": {"enabled": False},
        },
    },
}


class ProfileStore:
    """The list of saved profiles, which one is in use, and the auto-switch
    settings. There is always at least one profile."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path
        self.profiles: list[SavedProfile] = []
        self.active_id = ""
        self.auto = AutoSettings()
        # Where auto-switch was, so it carries on when the window opens or
        # closes (see autoswitch.AutoSwitcher).
        self.auto_state: dict[str, Any] = {}
        # Apps heard lately, newest first, as (app id, label): what the
        # Profiles page offers to pick from.
        self.recent_apps: list[tuple[str, str]] = []

    # ---- loading and saving ---------------------------------------------------

    @classmethod
    def load(cls, path: Path, current: Profile) -> "ProfileStore":
        store = cls(path)
        data: Any = None
        try:
            data = json.loads(path.read_text())
            if not isinstance(data, dict):
                raise ValueError("not an object")
        except FileNotFoundError:
            pass
        except (OSError, ValueError):
            # Keep the unreadable file so nothing is lost.
            try:
                os.replace(path, path.with_name(path.name + ".broken"))
            except OSError:
                pass
            data = None
        if data:
            seen: set[str] = set()
            raw = data.get("profiles")
            for item in raw if isinstance(raw, list) else []:
                saved = SavedProfile.from_dict(item)
                if saved and saved.id not in seen:
                    seen.add(saved.id)
                    store.profiles.append(saved)
            store.active_id = str(data.get("active") or "")
            store.auto = AutoSettings.from_dict(data.get("auto"))
            state = data.get("auto_state")
            store.auto_state = state if isinstance(state, dict) else {}
            recent = data.get("recent_apps")
            store.recent_apps = [(str(a[0]), str(a[1])) for a in (recent if isinstance(recent, list) else [])
                                 if isinstance(a, list) and len(a) == 2][:MAX_RECENT_APPS]
        if not store.profiles:
            # First start: the sound in use becomes the first profile.
            store.profiles.append(SavedProfile(id=uuid.uuid4().hex[:12], name="Everyday"))
            store.active_id = store.profiles[0].id
            store.capture(current)
        if store.get(store.active_id) is None:
            store.active_id = store.profiles[0].id
        return store

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": 1,
            "active": self.active_id,
            "auto": asdict(self.auto),
            "auto_state": self.auto_state,
            "recent_apps": [list(a) for a in self.recent_apps],
            "profiles": [asdict(p) for p in self.profiles],
        }

    def save(self) -> None:
        if self.path is None:
            return
        text = json.dumps(self.to_dict(), indent=2)
        try:
            if self.path.read_text() == text:
                return
        except (OSError, ValueError):
            pass
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(text)
        tmp.replace(self.path)

    # ---- reading ----------------------------------------------------------------

    def get(self, profile_id: str | None) -> SavedProfile | None:
        return next((p for p in self.profiles if p.id == profile_id), None)

    @property
    def active(self) -> SavedProfile:
        return self.get(self.active_id) or self.profiles[0]

    def for_trigger(self, key: str) -> SavedProfile | None:
        """The profile a trigger switches to. Several profiles can share one
        (two consoles on the same TV input); the last one used wins."""
        matches = [p for p in self.profiles if any(t.key == key for t in p.triggers)]
        return max(matches, key=lambda p: p.last_used) if matches else None

    def trigger_keys(self) -> set[str]:
        return {t.key for p in self.profiles for t in p.triggers}

    def unique_name(self, name: str) -> str:
        name = clean_name(name) or "Profile"
        taken = {p.name.casefold() for p in self.profiles}
        if name.casefold() not in taken:
            return name
        n = 2
        while f"{name} {n}".casefold() in taken:
            n += 1
        return f"{name} {n}"

    def remember_apps(self, apps: list[tuple[str, str]]) -> bool:
        """Note apps that are playing. Returns whether the list changed."""
        known = {app for app, _ in self.recent_apps}
        new = [a for a in apps if a[0] not in known]
        self.recent_apps = (new + self.recent_apps)[:MAX_RECENT_APPS]
        return bool(new)

    # ---- changing ---------------------------------------------------------------

    def capture(self, current: Profile) -> None:
        """Save the sound in use into the active profile."""
        active = self.active
        active.sound = extract_sound(current.to_dict())
        active.calibration = calibration_key(current)

    def add(self, name: str, icon: str, sound: dict[str, Any], calibration: str = "",
            triggers: list[Trigger] | None = None) -> SavedProfile:
        if len(self.profiles) >= MAX_PROFILES:
            raise ValueError(f"You can have up to {MAX_PROFILES} profiles")
        saved = SavedProfile(id=uuid.uuid4().hex[:12], name=self.unique_name(name),
                             icon=icon if icon in ICON_KEYS else "sound",
                             sound=copy.deepcopy(sound), triggers=list(triggers or []),
                             calibration=calibration)
        self.profiles.append(saved)
        return saved

    def new_from(self, current: Profile, template: str = "", name: str = "", icon: str = "") -> SavedProfile:
        """A new profile from the sound in use, or from a template on top of it."""
        sound = extract_sound(current.to_dict())
        t = TEMPLATES.get(template)
        if t:
            # Only what this version of the app knows about.
            known = {k: v for k, v in t["sound"].items() if k in sound}
            sound = _merge(sound, known)
        # A template can need more headroom, so let the switch check it.
        calibration = "" if t else calibration_key(current)
        return self.add(name or (t["name"] if t else "Profile"), icon or (t["icon"] if t else "sound"),
                        sound, calibration)

    def remove(self, profile_id: str) -> tuple[SavedProfile, int]:
        """Remove a profile that isn't in use. Returns it and its position, to
        undo with ``restore``."""
        saved = self.get(profile_id)
        if saved is None:
            raise ValueError("No such profile")
        if saved.id == self.active_id:
            raise ValueError("Switch to another profile first")
        index = self.profiles.index(saved)
        self.profiles.remove(saved)
        return saved, index

    def restore(self, saved: SavedProfile, index: int) -> None:
        if self.get(saved.id) is None:
            self.profiles.insert(index, saved)

    def move(self, profile_id: str, step: int) -> None:
        saved = self.get(profile_id)
        if saved is None:
            return
        i = self.profiles.index(saved)
        j = min(len(self.profiles) - 1, max(0, i + step))
        self.profiles.insert(j, self.profiles.pop(i))

    def activate(self, profile_id: str, current: Profile, now: float | None = None) -> Profile:
        """Make a profile the active one and return the settings to use."""
        from .engine.graph import suggested_preamp_db

        saved = self.get(profile_id)
        if saved is None:
            raise ValueError("No such profile")
        out = with_sound(current, saved.sound)
        out.name = saved.name
        key = calibration_key(out)
        if saved.calibration != key:
            # The speakers were corrected again since this profile was last
            # used, so make sure its boosts still can't clip.
            out.preamp_db = min(out.preamp_db, suggested_preamp_db(out))
        self.active_id = saved.id
        saved.last_used = time.time() if now is None else now
        self.capture(out)
        return out
