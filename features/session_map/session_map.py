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
from datetime import datetime
from pathlib import Path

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


# --- Store: the maps directory -------------------------------------------------

MAP_ID_RE = re.compile(r"^\d{4}-\d{2}-\d{2}-\d{2}$")
SESSION_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
TIME_FMT = "%Y-%m-%d %H:%M"


def valid_map_id(s: str) -> bool:
    return bool(MAP_ID_RE.fullmatch(s or ""))


def valid_session_id(s: str) -> bool:
    # fullmatch, so a trailing newline can't slip past "$"
    return bool(SESSION_ID_RE.fullmatch(s or ""))


def _map_files(directory: Path) -> list[Path]:
    """Only files named like a map id count; anything else in the folder is ignored."""
    if not directory.is_dir():
        return []
    return sorted(p for p in directory.glob("*.md") if MAP_ID_RE.fullmatch(p.stem))


def list_open(directory: Path) -> list[tuple[Path, SessionMap]]:
    """Open maps, newest map id first. A missing status reads as open."""
    out = []
    for p in reversed(_map_files(directory)):
        m = parse_map(p.read_text(encoding="utf-8"))
        if m.meta.get("status", "open") != "closed":
            out.append((p, m))
    return out


def create_next(directory: Path, now: datetime, assistant: str, session_id: str | None) -> Path:
    """Create the next free map for today. Exclusive create ("x") means two chats
    starting at the same moment can never take the same number."""
    if session_id is not None and not valid_session_id(session_id):
        raise ValueError(f"invalid session id: {session_id!r}")
    directory.mkdir(parents=True, exist_ok=True)
    day = now.strftime("%Y-%m-%d")
    for n in range(1, 100):
        map_id = f"{day}-{n:02d}"
        path = directory / f"{map_id}.md"
        try:
            with open(path, "x", encoding="utf-8") as f:
                f.write(new_map_text(map_id, now.strftime(TIME_FMT), assistant, session_id))
            return path
        except FileExistsError:
            continue
    raise RuntimeError(f"no free map number left for {day}")


def find_by_session(directory: Path, session_id: str) -> Path | None:
    for p, m in list_open(directory):
        if session_id in (m.meta.get("sessions") or []):
            return p
    return None


def _edit_meta(path: Path, changes: dict[str, str | list[str]]) -> None:
    text = path.read_text(encoding="utf-8")
    for k, v in changes.items():
        text = set_meta(text, k, v)
    path.write_text(text, encoding="utf-8")


def bind_session(path: Path, session_id: str, now: datetime) -> None:
    if not valid_session_id(session_id):
        raise ValueError(f"invalid session id: {session_id!r}")
    sessions = parse_map(path.read_text(encoding="utf-8")).meta.get("sessions") or []
    if not isinstance(sessions, list):
        sessions = [sessions]
    if session_id not in sessions:
        sessions = sessions + [session_id]
    _edit_meta(path, {"sessions": sessions, "updated": now.strftime(TIME_FMT)})


def close_map(path: Path, now: datetime) -> None:
    _edit_meta(path, {"status": "closed", "updated": now.strftime(TIME_FMT)})


def summary_line(m: SessionMap) -> str:
    now_items = m.sections.get("Now") or []
    return (f"`{m.meta.get('map', '?')}` · now: {now_items[0] if now_items else '(none)'}"
            f" · {len(m.sections.get('Open', []))} open, {len(m.sections.get('Parked', []))} parked"
            f" · updated {m.meta.get('updated', '?')}")


# --- Sweep: day close -----------------------------------------------------------

@dataclass(frozen=True)
class Item:
    map_id: str
    section: str  # "Open" | "Parked"
    text: str


def open_items(directory: Path) -> list[Item]:
    """Open and Parked lines across all open maps: oldest map first, Open before
    Parked, file order within each. The operator sees this list numbered from 1."""
    items = []
    for _, m in reversed(list_open(directory)):
        map_id = str(m.meta.get("map", "?"))
        for section in ("Open", "Parked"):
            items += [Item(map_id, section, t) for t in m.sections.get(section, [])]
    return items


def inbox_line(item: Item, now: datetime) -> str:
    text = re.sub(r"[\r\n]+", " ", item.text)
    return f"- {now.strftime(TIME_FMT)} — [map {item.map_id}] {text}\n"


def sweep(directory: Path, inbox: Path, now: datetime, skip: set[int]) -> int:
    """Append every item not in skip (1-based) to the inbox, then close every open
    map. The inbox is appended to, never rewritten. Lines are written before maps
    close, so a crash in between can duplicate a line but never lose one."""
    lines = [inbox_line(it, now) for n, it in enumerate(open_items(directory), 1) if n not in skip]
    if lines:
        existing = inbox.read_text(encoding="utf-8") if inbox.exists() else ""
        with open(inbox, "a", encoding="utf-8") as f:
            if existing and not existing.endswith("\n"):
                f.write("\n")
            f.writelines(lines)
    for p, _ in list_open(directory):
        close_map(p, now)
    return len(lines)
