"""Discover audio output devices through ``pw-dump``."""

from __future__ import annotations

import json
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


def parse_dump(text: str) -> list[dict[str, Any]]:
    """Parse pw-dump output. When objects change while it runs, pw-dump
    prints more JSON arrays after the first one with the updates (an object
    with ``"info": null`` was removed), so apply them in order."""
    decoder = json.JSONDecoder()
    objects: dict[int, dict[str, Any]] = {}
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
        for obj in chunk if isinstance(chunk, list) else []:
            if not isinstance(obj, dict) or "id" not in obj:
                continue
            if obj.get("info") is None and "type" not in obj:
                objects.pop(obj["id"], None)
            elif obj["id"] in objects and "type" not in obj:
                objects[obj["id"]].update(obj)
            else:
                objects[obj["id"]] = obj
    return list(objects.values())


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


def guess_main_device(sinks: list[Sink]) -> Sink | None:
    """Prefer a Sound Blaster, then any non-HDMI 8-channel device."""
    for s in sinks:
        if "sound blaster" in s.description.lower() or "creative" in s.name.lower():
            return s
    for s in sinks:
        if s.channels >= 8 and not s.is_hdmi:
            return s
    return sinks[0] if sinks else None
