"""Read release notes written in the CHANGELOG.md format."""

from __future__ import annotations

import html
import re
from dataclasses import dataclass, field
from pathlib import Path

REPO_URL = "https://github.com/jomeloche/surround-tuner"

# Next to the package, both in the source folder and in an installed copy.
CHANGELOG_PATH = Path(__file__).resolve().parent.parent / "CHANGELOG.md"

_RELEASE = re.compile(r"^## \[?v?(?P<version>\d+(?:\.\d+)+)\]?(?:\s*\((?P<date>[^)]+)\))?\s*$")


@dataclass
class Notes:
    version: str
    date: str = ""
    body: str = ""


@dataclass
class Block:
    """A heading, a bullet or a paragraph."""

    kind: str  # "heading", "bullet", "text"
    text: str = field(default="")


def parse_version(text: str) -> tuple[int, ...] | None:
    """``"v0.3.0"`` → ``(0, 3)``; ``None`` if it isn't a plain version.
    Trailing zeros are dropped, so 0.3 and 0.3.0 are the same version."""
    m = re.fullmatch(r"v?(\d+(?:\.\d+)*)", text.strip())
    if not m:
        return None
    parts = [int(p) for p in m.group(1).split(".")]
    while len(parts) > 1 and parts[-1] == 0:
        parts.pop()
    return tuple(parts)


def is_newer(candidate: str, current: str) -> bool:
    a, b = parse_version(candidate), parse_version(current)
    return a is not None and b is not None and a > b


def parse_changelog(text: str) -> list[Notes]:
    """Every released version, in file order. "Unreleased" is left out."""
    out: list[Notes] = []
    current: Notes | None = None
    for line in text.splitlines():
        if line.startswith("## "):
            m = _RELEASE.match(line)
            current = Notes(m["version"], m["date"] or "") if m else None
            if current:
                out.append(current)
        elif current is not None:
            current.body += line + "\n"
    for notes in out:
        notes.body = notes.body.strip()
    return out


def load() -> list[Notes]:
    try:
        return parse_changelog(CHANGELOG_PATH.read_text(encoding="utf-8"))
    except OSError:
        return []


def blocks(body: str) -> list[Block]:
    """Split simple Markdown into headings, bullets and paragraphs."""
    out: list[Block] = []
    joinable = False
    for raw in body.splitlines():
        line = raw.strip()
        if not line or line.startswith("<!--"):
            joinable = False
            continue
        if m := re.match(r"#{1,6}\s+(.*)", line):
            out.append(Block("heading", m.group(1)))
            joinable = False
        elif m := re.match(r"[-*+]\s+(.*)", line):
            out.append(Block("bullet", m.group(1)))
            joinable = True
        elif joinable:
            out[-1].text += " " + line
        else:
            out.append(Block("text", line))
            joinable = True
    return out


def to_markup(text: str) -> str:
    """Inline Markdown (bold, code, links) to Pango markup."""

    def link(m: re.Match) -> str:
        url = m.group(2)
        if not re.match(r"https?://", url):
            url = f"{REPO_URL}/blob/main/{url.lstrip('./')}"
        return f'<a href="{url}">{m.group(1)}</a>'

    # Code spans are kept apart so nothing inside them is formatted.
    parts = re.split(r"`([^`]+)`", text)
    for i, part in enumerate(parts):
        part = html.escape(part, quote=True)
        if i % 2:
            parts[i] = f"<tt>{part}</tt>"
        else:
            part = re.sub(r"\[([^\]]+)\]\(([^)\s]+)\)", link, part)
            parts[i] = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", part)
    return "".join(parts)
