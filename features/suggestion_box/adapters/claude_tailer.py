"""Claude Code transcript JSONL -> TurnEvent.

Vendor format is quarantined here. When Anthropic changes the transcript shape,
this module breaks and nothing downstream notices (spec §3.2). Every parse
failure returns None rather than raising, so one bad line cannot stop the feed.

KNOWN LIMITATION: `injected` touches cannot be recovered from Claude Code
transcripts. Auto-injected context (CLAUDE.md, memory files) is composed
server-side and never written to the JSONL. Verified across 68 transcripts,
2026-08-01: zero system-reminder blocks carry file paths. The system-reminder
parsing below is kept because it is correct if the format ever changes and
because removing it would erase the evidence of what was tried -- but on
real data today it will always yield zero `injected` touches. Injected
touches must come from the injecting mechanism itself (a SessionStart hook,
or Ariel emitting directly), not from reading transcripts.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Iterator

from ..models import Touch, TurnEvent

_PATH_RE = re.compile(r"\b((?:[\w.-]+/)*[\w.-]+\.md)\b")
_REMINDER_RE = re.compile(r"<system-reminder>(.*?)</system-reminder>", re.S)

# tool_use input keys that carry a file path
_PATH_KEYS = ("file_path", "path", "notebook_path", "filePath")


def _norm(path: str, cwd: str = "") -> str:
    """Normalize to a project-relative path so one file has one ledger key."""
    if cwd and path.startswith(cwd.rstrip("/") + "/"):
        return path[len(cwd.rstrip("/")) + 1:]
    for marker in ("/vault/", "/Marlin/"):
        if marker in path:
            return path.split(marker, 1)[1]
    return path.lstrip("/")


def _blocks(content) -> list:
    return content if isinstance(content, list) else []


def parse_line(line: str) -> TurnEvent | None:
    try:
        d = json.loads(line)
    except (json.JSONDecodeError, TypeError):
        return None
    if not isinstance(d, dict):
        return None
    if d.get("type") not in ("user", "assistant"):
        return None
    msg = d.get("message")
    if not isinstance(msg, dict):
        return None

    cwd = d.get("cwd") or ""
    content = msg.get("content")
    role = "user" if d.get("type") == "user" else "assistant"
    touches: list[Touch] = []
    text_parts: list[str] = []

    if isinstance(content, str):
        text_parts.append(content)
    for b in _blocks(content):
        btype = b.get("type")
        if btype == "text":
            text_parts.append(b.get("text", ""))
        elif btype == "tool_use":
            inp = b.get("input") or {}
            for key in _PATH_KEYS:
                val = inp.get(key)
                if isinstance(val, str) and val.endswith(".md"):
                    touches.append(Touch(_norm(val, cwd), "tool"))
        # 'thinking' blocks are deliberately excluded: not conversation.

    text = "\n".join(t for t in text_parts if t)

    # Injected context arrives inside system-reminder blocks.
    for reminder in _REMINDER_RE.findall(text):
        for m in _PATH_RE.findall(reminder):
            touches.append(Touch(_norm(m, cwd), "injected"))

    # Paths named in assistant prose are citations.
    if role == "assistant":
        prose = _REMINDER_RE.sub(" ", text)
        injected = {t.path for t in touches if t.kind == "injected"}
        tooled = {t.path for t in touches if t.kind == "tool"}
        for m in _PATH_RE.findall(prose):
            p = _norm(m, cwd)
            if p not in injected and p not in tooled:
                touches.append(Touch(p, "cited"))

    # Dedupe while preserving order.
    seen, unique = set(), []
    for t in touches:
        key = (t.path, t.kind)
        if key not in seen:
            seen.add(key)
            unique.append(t)

    return TurnEvent(
        agent="claude",
        session_id=d.get("sessionId", ""),
        operator=d.get("operator") or "unknown",
        ts=d.get("timestamp", ""),
        role=role,
        text=text,
        touches=unique,
    )


def tail(path: Path, from_offset: int = 0) -> Iterator[TurnEvent]:
    """Yield events appended after from_offset. Caller tracks the offset."""
    p = Path(path)
    if not p.exists():
        return
    with p.open("r", encoding="utf-8", errors="replace") as fh:
        fh.seek(from_offset)
        for line in fh:
            ev = parse_line(line)
            if ev is not None:
                yield ev
