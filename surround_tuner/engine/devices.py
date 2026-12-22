"""Discover audio output devices through ``pw-dump``."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

from . import host
from .pwconfig import OUR_NODE_PREFIX


@dataclass(frozen=True)
class Sink:
    id: int
    name: str
    description: str
    channels: int
    positions: tuple[str, ...]
    bus: str = ""

    @property
    def is_hdmi(self) -> bool:
        text = f"{self.name} {self.description}".lower()
        return "hdmi" in text or "displayport" in text

    @property
    def label(self) -> str:
        if self.channels:
            return f"{self.description} ({self.channels} ch)"
        return self.description


def _positions(props: dict[str, Any], params: dict[str, Any]) -> tuple[str, ...]:
    pos = props.get("audio.position")
    if isinstance(pos, str):
        return tuple(p for p in pos.strip("[] ").replace(",", " ").split() if p)
    for key in ("Format", "EnumFormat"):
        for fmt in params.get(key, []) or []:
            if isinstance(fmt, dict) and isinstance(fmt.get("position"), list):
                return tuple(fmt["position"])
    return ()


def parse_sinks(dump: list[dict[str, Any]]) -> list[Sink]:
    sinks = []
    for obj in dump:
        if obj.get("type") != "PipeWire:Interface:Node":
            continue
        info = obj.get("info") or {}
        props = info.get("props") or {}
        if props.get("media.class") != "Audio/Sink":
            continue
        name = props.get("node.name", "")
        if not name or name.startswith(OUR_NODE_PREFIX):
            continue
        positions = _positions(props, info.get("params") or {})
        channels = props.get("audio.channels") or len(positions)
        try:
            channels = int(channels)
        except (TypeError, ValueError):
            channels = len(positions)
        sinks.append(Sink(
            id=int(obj.get("id", 0)),
            name=name,
            description=props.get("node.description") or props.get("node.nick") or name,
            channels=channels,
            positions=positions,
            bus=props.get("device.bus", "") or props.get("api.alsa.card.name", ""),
        ))
    sinks.sort(key=lambda s: (-s.channels, s.description.lower()))
    return sinks


@dataclass(frozen=True)
class Source:
    """A capture device, such as the X4's line/optical input."""

    id: int
    name: str
    description: str
    channels: int
    state: str = ""

    @property
    def is_digital(self) -> bool:
        text = f"{self.name} {self.description}".lower()
        return any(w in text for w in ("iec958", "spdif", "s/pdif", "optical", "digital"))

    @property
    def is_creative(self) -> bool:
        text = f"{self.name} {self.description}".lower()
        return "sound blaster" in text or "creative" in text

    @property
    def label(self) -> str:
        return self.description


def parse_sources(dump: list[dict[str, Any]]) -> list[Source]:
    """Hardware inputs, without monitors of outputs and without our own nodes."""
    sources = []
    for obj in dump:
        if obj.get("type") != "PipeWire:Interface:Node":
            continue
        info = obj.get("info") or {}
        props = info.get("props") or {}
        if props.get("media.class") not in ("Audio/Source", "Audio/Source/Virtual"):
            continue
        name = props.get("node.name", "")
        if not name or name.startswith(OUR_NODE_PREFIX) or name.endswith(".monitor"):
            continue
        positions = _positions(props, info.get("params") or {})
        try:
            channels = int(props.get("audio.channels") or len(positions))
        except (TypeError, ValueError):
            channels = len(positions)
        sources.append(Source(
            id=int(obj.get("id", 0)),
            name=name,
            description=props.get("node.description") or props.get("node.nick") or name,
            channels=channels,
            state=str(info.get("state") or ""),
        ))
    # Likely TV inputs first: digital inputs, then the Sound Blaster's.
    sources.sort(key=lambda s: (not s.is_digital, not s.is_creative, s.description.lower()))
    return sources


def guess_tv_input(sources: list[Source]) -> Source | None:
    """Prefer a digital input on the Sound Blaster, then any digital input,
    then the Sound Blaster's line/optical input."""
    for test in (lambda s: s.is_digital and s.is_creative, lambda s: s.is_digital,
                 lambda s: s.is_creative):
        for s in sources:
            if test(s):
                return s
    return None


def node_state(node_name: str, dump: list[dict[str, Any]] | None = None) -> str | None:
    """The PipeWire state of a node ("running", "idle", "suspended", "error"),
    or ``None`` when it doesn't exist."""
    for obj in dump if dump is not None else pw_dump():
        if obj.get("type") != "PipeWire:Interface:Node":
            continue
        info = obj.get("info") or {}
        if (info.get("props") or {}).get("node.name") == node_name:
            return str(info.get("state") or "")
    return None


class DumpState:
    """The objects described by pw-dump's output so far. When objects change
    while it runs (always, with ``--monitor``), pw-dump prints more JSON
    arrays with the updates after the first one. An object with
    ``"info": null`` was removed."""

    def __init__(self) -> None:
        self.objects: dict[int, dict[str, Any]] = {}

    def update(self, chunk: Any) -> None:
        for obj in chunk if isinstance(chunk, list) else []:
            if not isinstance(obj, dict) or "id" not in obj:
                continue
            if obj.get("info") is None and "type" not in obj:
                self.objects.pop(obj["id"], None)
            elif obj["id"] in self.objects and "type" not in obj:
                self.objects[obj["id"]].update(obj)
            else:
                self.objects[obj["id"]] = obj

    def dump(self) -> list[dict[str, Any]]:
        return list(self.objects.values())


def parse_dump(text: str) -> list[dict[str, Any]]:
    """Parse the output of one pw-dump run."""
    decoder = json.JSONDecoder()
    state = DumpState()
    pos = 0
    while True:
        while pos < len(text) and text[pos].isspace():
            pos += 1
        if pos >= len(text):
            break
        try:
            chunk, pos = decoder.raw_decode(text, pos)
        except ValueError:
            break
        state.update(chunk)
    return state.dump()


def pw_dump() -> list[dict[str, Any]]:
    res = host.run(["pw-dump"], timeout=10)
    if not res.ok:
        return []
    return parse_dump(res.stdout)


def list_sinks() -> list[Sink]:
    return parse_sinks(pw_dump())


def list_sources() -> list[Source]:
    return parse_sources(pw_dump())


def find_node_id(node_name: str, dump: list[dict[str, Any]] | None = None) -> int | None:
    for obj in dump if dump is not None else pw_dump():
        if obj.get("type") != "PipeWire:Interface:Node":
            continue
        props = (obj.get("info") or {}).get("props") or {}
        if props.get("node.name") == node_name:
            return int(obj["id"])
    return None


def _app_stream_props(obj: dict[str, Any]) -> dict[str, Any] | None:
    """The properties of an app's playback stream, or ``None`` for anything
    else, including our own streams."""
    if obj.get("type") != "PipeWire:Interface:Node":
        return None
    props = (obj.get("info") or {}).get("props") or {}
    if props.get("media.class") != "Stream/Output/Audio":
        return None
    if str(props.get("node.name", "")).startswith(OUR_NODE_PREFIX):
        return None
    # The outputs of other filters and loopbacks are not apps.
    if props.get("node.link-group"):
        return None
    return props


def app_stream_ids(dump: list[dict[str, Any]]) -> list[int]:
    return [int(o["id"]) for o in dump if _app_stream_props(o) is not None]


def pulse_streams_exist(dump: list[dict[str, Any]]) -> bool:
    """Whether any app has a stream open through pipewire-pulse, playing or
    recording."""
    for obj in dump:
        if obj.get("type") != "PipeWire:Interface:Node":
            continue
        props = (obj.get("info") or {}).get("props") or {}
        if (str(props.get("media.class", "")).startswith("Stream/")
                and props.get("client.api") == "pipewire-pulse"):
            return True
    return False


# Programs that run other programs: their name says nothing about the app.
_GENERIC_BINARY = re.compile(r"^(wine.*|.*preloader|python[0-9.]*|electron[0-9]*|java|pw-play|pw-cat|gjs|node)$")


@dataclass(frozen=True)
class PlayingApp:
    """An app with a playback stream."""

    app: str  # stable id to remember it by, lower case
    label: str
    names: tuple[str, ...] = ()  # everything it can be recognised by


def parse_app(props: dict[str, Any]) -> PlayingApp | None:
    def get(*keys: str) -> str:
        for key in keys:
            value = str(props.get(key) or "").strip()
            if value:
                return value
        return ""

    if get("media.role").lower() in ("event", "notification"):
        return None
    app_id = get("pipewire.access.portal.app_id", "application.id")
    binary = get("application.process.binary").rsplit("/", 1)[-1]
    name = get("application.name", "node.name")
    if _GENERIC_BINARY.match(binary.lower()):
        binary = ""
    names = tuple(dict.fromkeys(n.lower() for n in (app_id, binary, name) if n))
    if not names:
        return None
    return PlayingApp(names[0], name or binary or app_id, names)


def playing_apps(dump: list[dict[str, Any]]) -> list[PlayingApp]:
    """Apps that are playing now. A paused app's stream isn't running."""
    apps: dict[str, PlayingApp] = {}
    for obj in dump:
        props = _app_stream_props(obj)
        if props is None or obj["info"].get("state") != "running":
            continue
        app = parse_app(props)
        if app:
            apps.setdefault(app.app, app)
    return sorted(apps.values(), key=lambda a: a.label.lower())


def default_sink_name(dump: list[dict[str, Any]]) -> str | None:
    for obj in dump:
        if obj.get("type") != "PipeWire:Interface:Metadata":
            continue
        for item in obj.get("metadata") or []:
            if item.get("key") == "default.audio.sink":
                value = item.get("value")
                return value.get("name") if isinstance(value, dict) else None
    return None


@dataclass(frozen=True)
class Volume:
    node_id: int
    level: float  # 0..1 as shown by desktop volume controls (cubic scale)
    muted: bool


def node_volume(node_name: str | None, dump: list[dict[str, Any]]) -> Volume | None:
    for obj in dump:
        if obj.get("type") != "PipeWire:Interface:Node":
            continue
        info = obj.get("info") or {}
        if node_name is None or (info.get("props") or {}).get("node.name") != node_name:
            continue
        for props in (info.get("params") or {}).get("Props") or []:
            volumes = props.get("channelVolumes") if isinstance(props, dict) else None
            if volumes:
                level = max(0.0, max(float(v) for v in volumes)) ** (1 / 3)
                return Volume(int(obj["id"]), round(level, 3), bool(props.get("mute")))
        return None
    return None


def guess_main_device(sinks: list[Sink]) -> Sink | None:
    """Prefer a Sound Blaster, then any non-HDMI 8-channel device."""
    for s in sinks:
        if "sound blaster" in s.description.lower() or "creative" in s.name.lower():
            return s
    for s in sinks:
        if s.channels >= 8 and not s.is_hdmi:
            return s
    return sinks[0] if sinks else None
