"""Serialise Python values to PipeWire's SPA-JSON config syntax."""

from __future__ import annotations

import math
import re
from typing import Any

_BARE_KEY = re.compile(r"^[A-Za-z_][A-Za-z0-9_.\-]*$")


class Raw(str):
    """A value written verbatim (for example a bare word such as ``ifexists``)."""


def _string(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
    return f'"{escaped}"'


def _key(key: str) -> str:
    return key if _BARE_KEY.match(key) else _string(key)


def _number(value: float) -> str:
    if isinstance(value, bool):
        raise TypeError
    if isinstance(value, int):
        return str(value)
    if not math.isfinite(value):
        raise ValueError(f"non-finite number in config: {value}")
    text = f"{value:.9g}"
    if "e" in text or "E" in text:
        text = f"{value:.12f}".rstrip("0").rstrip(".") or "0"
    return text


def dumps(value: Any, indent: int = 0, step: int = 4) -> str:
    pad = " " * indent
    inner = " " * (indent + step)
    if isinstance(value, Raw):
        return str(value)
    if value is None:
        return "null"
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, (int, float)):
        return _number(value)
    if isinstance(value, str):
        return _string(value)
    if isinstance(value, dict):
        if not value:
            return "{ }"
        lines = [f"{inner}{_key(k)} = {dumps(v, indent + step, step)}" for k, v in value.items()]
        return "{\n" + "\n".join(lines) + f"\n{pad}}}"
    if isinstance(value, (list, tuple)):
        if not value:
            return "[ ]"
        if all(not isinstance(v, (dict, list, tuple)) for v in value):
            return "[ " + " ".join(dumps(v) for v in value) + " ]"
        lines = [f"{inner}{dumps(v, indent + step, step)}" for v in value]
        return "[\n" + "\n".join(lines) + f"\n{pad}]"
    raise TypeError(f"cannot serialise {type(value).__name__} to SPA-JSON")


def dump_document(sections: dict[str, Any]) -> str:
    """A top-level config file: ``key = value`` sections without outer braces."""
    return "\n\n".join(f"{_key(k)} = {dumps(v)}" for k, v in sections.items()) + "\n"
