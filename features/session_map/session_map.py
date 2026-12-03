#!/usr/bin/env python3
"""Session map: one Markdown file per chat, recording where the conversation
has been (Done), where it is (Now), and what was left (Open, Parked).

The assistant edits the map body directly. This script only creates map files,
edits their frontmatter, lists open maps, and sweeps open lines to the inbox at
day close. It is stdlib-only and self-contained, so an instance can run it
straight from the framework's main branch with no install step.

Spec: docs/superpowers/specs/2026-12-03-session-map-design.md
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

SECTIONS: tuple[str, ...] = ("Done", "Now", "Open", "Parked")


# --- File format ---------------------------------------------------------------

@dataclass
class SessionMap:
    """A read-only view of one map file. Never written back as a whole:
    edits go through set_meta so the assistant's body text is untouched."""
    meta: dict[str, str | list[str]] = field(default_factory=dict)
    sections: dict[str, list[str]] = field(default_factory=dict)


def _split_frontmatter(text: str) -> tuple[list[str] | None, str]:
    """Return (frontmatter lines, body). None if the file has no frontmatter."""
    if not text.startswith("---\n"):
        return None, text
    end = text.find("\n---", 4)
    if end == -1:
        return None, text
    return text[4:end].split("\n"), text[end + 4:]


def _parse_value(raw: str) -> str | list[str]:
    raw = raw.strip()
    if raw.startswith("["):
        inner = raw[1:raw.rfind("]")] if "]" in raw else raw[1:]
        return [v.strip().strip('"\'') for v in inner.split(",") if v.strip()]
    if raw[:1] in "\"'" and raw[-1:] == raw[:1] and len(raw) >= 2:
        return raw[1:-1]
    return re.sub(r"\s+#.*$", "", raw)  # drop a trailing "# comment"


def parse_map(text: str) -> SessionMap:
    """Read a map. Tolerant: never raises on hand-edited or malformed input."""
    text = text.replace("\r\n", "\n")
    fm, body = _split_frontmatter(text)
    meta: dict[str, str | list[str]] = {}
    for line in fm or []:
        key, sep, value = line.partition(":")
        if sep and key.strip() and not key.startswith((" ", "#")):
            meta[key.strip()] = _parse_value(value)

    sections: dict[str, list[str]] = {s: [] for s in SECTIONS}
    current: str | None = None
    for line in body.split("\n"):
        if line.startswith("## "):
            name = line[3:].strip()
            current = name if name in sections else None  # unknown heading ends the section
            continue
        if current is None or not line.strip():
            continue
        sections[current].append(line[2:].strip() if line.startswith("- ") else line.strip())
    return SessionMap(meta=meta, sections=sections)


def _render_value(value: str | list[str]) -> str:
    if isinstance(value, list):
        return "[" + ", ".join(value) + "]"
    return f'"{value}"' if re.search(r"[:#\[\]]", value) else value


def new_map_text(map_id: str, started: str, assistant: str, session_id: str | None) -> str:
    sessions = [session_id] if session_id else []
    head = "\n".join([
        "---",
        f"map: {map_id}",
        "type: session-map",
        "status: open",
        f"started: {_render_value(started)}",
        f"updated: {_render_value(started)}",
        f"assistant: {_render_value(assistant)}",
        f"author: {_render_value(assistant)}",
        f"sessions: {_render_value(sessions)}",
        "---",
    ])
    return head + "\n" + "".join(f"\n## {s}\n" for s in SECTIONS)


def set_meta(text: str, key: str, value: str | list[str]) -> str:
    """Replace one frontmatter key's line, or insert it before the closing ---.
    Every other byte of the file is preserved, except that CRLF line endings
    are normalized to LF (otherwise a CRLF header is not recognized and a
    second one would be stacked on top)."""
    text = text.replace("\r\n", "\n")
    fm, body = _split_frontmatter(text)
    line = f"{key}: {_render_value(value)}"
    if fm is None:
        return f"---\n{line}\n---\n" + text
    for i, existing in enumerate(fm):
        if existing.partition(":")[0].strip() == key and not existing.startswith(" "):
            fm[i] = line
            break
    else:
        fm.append(line)
    return "---\n" + "\n".join(fm) + "\n---" + body
