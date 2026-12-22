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

import argparse
import hashlib
import json
import re
import shlex
import subprocess
import sys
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


def _parse_scalar(raw: str) -> str:
    raw = raw.strip()
    if len(raw) >= 2 and raw[0] == raw[-1] == '"':
        try:
            return json.loads(raw)  # we write double-quoted values as JSON strings
        except ValueError:
            return raw[1:-1]
    if len(raw) >= 2 and raw[0] == raw[-1] == "'":
        return raw[1:-1].replace("''", "'")
    return re.sub(r"\s+#.*$", "", raw)  # drop a trailing "# comment"


def _parse_value(raw: str) -> str | list[str]:
    raw = raw.strip()
    if raw.startswith("["):
        inner = raw[1:raw.rfind("]")] if "]" in raw else raw[1:]
        return [_parse_scalar(v) for v in inner.split(",") if v.strip()]
    return _parse_scalar(raw)


def _is_list_item(line: str) -> bool:
    return line.lstrip().startswith("- ") or line.strip() == "-"


def _heading(name: str) -> str | None:
    """Section for a "## " heading: case-insensitive, trailing colon ignored."""
    name = name.strip().rstrip(":").strip().lower()
    return next((s for s in SECTIONS if s.lower() == name), None)


def parse_map(text: str) -> SessionMap:
    """Read a map. Tolerant: never raises on hand-edited or malformed input."""
    text = text.replace("\r\n", "\n")
    fm, body = _split_frontmatter(text)
    meta: dict[str, str | list[str]] = {}
    lines = fm or []
    i = 0
    while i < len(lines):
        key, sep, value = lines[i].partition(":")
        i += 1
        if not (sep and key.strip() and not key.startswith((" ", "#", "-"))):
            continue
        if value.strip():
            meta[key.strip()] = _parse_value(value)
            continue
        # empty value: a block list (Obsidian writes lists one item per line)
        items = []
        while i < len(lines) and _is_list_item(lines[i]):
            items.append(_parse_scalar(lines[i].lstrip()[1:]))
            i += 1
        meta[key.strip()] = items if items else ""

    sections: dict[str, list[str]] = {s: [] for s in SECTIONS}
    current: str | None = None
    for line in body.split("\n"):
        if line.startswith("## "):
            current = _heading(line[3:])  # unknown heading ends the section
            continue
        if current is None or not line.strip():
            continue
        sections[current].append(line[2:].strip() if line.startswith("- ") else line.strip())
    return SessionMap(meta=meta, sections=sections)


_YAML_WORDS = {"yes", "no", "y", "n", "true", "false", "on", "off", "null", "~"}
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


def _render_scalar(v: str) -> str:
    """Plain if YAML would read it back unchanged, else a JSON string (which is
    also a valid YAML double-quoted string, with escaping done right)."""
    v = str(v)
    plain_unsafe = (
        v == "" or v != v.strip() or _CONTROL.search(v)
        or re.search(r"[:#\[\]{},\"'\\]", v)
        or v[0] in "-?*&!|>%@`"
        or v.lower() in _YAML_WORDS
        or re.fullmatch(r"[-+]?[\d._]+([eE][-+]?\d+)?", v)
    )
    return json.dumps(v) if plain_unsafe else v


def _render_value(value: str | list[str]) -> str:
    if isinstance(value, list):
        return "[" + ", ".join(_render_scalar(x) for x in value) + "]"
    return _render_scalar(value)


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
        if existing.partition(":")[0].strip() == key and not existing.startswith((" ", "-")):
            j = i + 1
            while j < len(fm) and _is_list_item(fm[j]):
                j += 1
            fm[i:j] = [line]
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
    return sorted(p for p in directory.glob("*.md") if MAP_ID_RE.fullmatch(p.stem) and p.is_file())


def list_open(directory: Path) -> list[tuple[Path, SessionMap]]:
    """Open maps, newest map id first. A missing status reads as open."""
    out = []
    for p in reversed(_map_files(directory)):
        try:  # one unreadable file must not hide the others
            m = parse_map(p.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            continue
        if m.meta.get("status", "open") != "closed":
            out.append((p, m))
    return out


def create_next(directory: Path, now: datetime, assistant: str, session_id: str | None) -> Path:
    """Create the next free map for today. Exclusive create ("x") means two chats
    starting at the same moment can never take the same number."""
    if session_id is not None and not valid_session_id(session_id):
        raise ValueError(f"invalid session id: {session_id!r}")
    if _CONTROL.search(assistant):
        raise ValueError("assistant name must not contain line breaks or control characters")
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


def _sessions(m: SessionMap) -> list[str]:
    """Always a list: a hand-edited "sessions: s-1" must not substring-match "s-12"."""
    v = m.meta.get("sessions") or []
    return v if isinstance(v, list) else [v]


def find_by_session(directory: Path, session_id: str) -> Path | None:
    for p, m in list_open(directory):
        if session_id in _sessions(m):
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
    sessions = _sessions(parse_map(path.read_text(encoding="utf-8")))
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


# --- Staleness check: is the map behind the work? ---------------------------------

def _pathspec(repo: Path, exclude: Path | None, ignore: tuple[str, ...]) -> list[str]:
    """Git arguments leaving out the maps directory and the ignored paths; [] when nothing is."""
    out = [f":(exclude){i}" for i in ignore]
    if exclude is not None:
        try:
            rel = exclude.resolve().relative_to(repo.resolve())
        except ValueError:  # maps directory outside the repo: nothing to exclude
            rel = None
        if rel is not None and rel != Path("."):
            out.append(f":(exclude){rel.as_posix()}")
    return ["--", ".", *out] if out else []


def changed_since(repo: Path, since: datetime, exclude: Path | None = None,
                  ignore: tuple[str, ...] = ()) -> list[str]:
    """Uncommitted files (edited or new) written after since, newest first. A deleted file has
    no time to compare, so it isn't counted."""
    cmd = ["git", "--no-optional-locks", "-C", str(repo), "status", "--porcelain", "-z",
           "--no-renames", "--untracked-files=all", *_pathspec(repo, exclude, ignore)]
    out = subprocess.run(cmd, capture_output=True, text=True, check=True, timeout=10).stdout
    found = []
    for entry in out.split("\0"):
        name = entry[3:]
        try:
            written = (repo / name).stat().st_mtime if name else 0
        except OSError:
            continue
        if written > since.timestamp():
            found.append((written, name))
    return [name for _, name in sorted(found, reverse=True)]


def commits_since(repo: Path, since: datetime, exclude: Path | None = None,
                  ignore: tuple[str, ...] = ()) -> list[str]:
    """Subjects of commits in repo whose committer time is after since, newest first,
    at most 200. Commits that touch only `exclude` (the maps directory) or ignored paths are
    left out: committing the map is not work the map is behind on."""
    cmd = ["git", "-C", str(repo), "log", "-n", "200",
           f"--since={since.strftime('%Y-%m-%d %H:%M:%S')}", "--format=%ct %s", *_pathspec(repo, exclude, ignore)]
    out = subprocess.run(cmd, capture_output=True, text=True, check=True, timeout=10).stdout
    cutoff = int(since.timestamp())  # %ct is whole seconds
    subjects = []
    for line in out.splitlines():
        ts, _, subject = line.partition(" ")
        if ts.isdigit() and int(ts) > cutoff:
            subjects.append(subject)
    return subjects


def staleness_line(path: Path, repo: Path, now: datetime, stale_minutes: int = 30,
                   ignore: tuple[str, ...] = ()) -> str | None:
    """One line saying the map is behind, or None when it is current. Behind means: last written
    at least stale_minutes ago, and at least one commit or uncommitted file change since then."""
    written = datetime.fromtimestamp(path.stat().st_mtime)
    age = int((now - written).total_seconds() // 60)
    if age < stale_minutes:
        return None
    subjects = commits_since(repo, written, exclude=path.parent, ignore=ignore)
    files = changed_since(repo, written, exclude=path.parent, ignore=ignore)
    work = []
    if subjects:
        shown = "; ".join(s if len(s) <= 70 else s[:69] + "…" for s in subjects[:5])
        more = f" (+{len(subjects) - 5} more)" if len(subjects) > 5 else ""
        count = "200+" if len(subjects) >= 200 else str(len(subjects))
        work.append(f"{count} commit{'' if len(subjects) == 1 else 's'} since: {shown}{more}")
    if files:
        more = f" (+{len(files) - 5} more)" if len(files) > 5 else ""
        work.append(f"{len(files)} uncommitted file{'' if len(files) == 1 else 's'} changed since: "
                    f"{', '.join(files[:5])}{more}")
    if not work:
        return None
    return (f"Session map {path.stem} last written {written.strftime('%H:%M')} ({age} min ago); "
            f"{'. '.join(work)}. Bring it up to date.")


def _repo_root(directory: Path) -> Path:
    out = subprocess.run(["git", "-C", str(directory), "rev-parse", "--show-toplevel"],
                         capture_output=True, text=True, check=True, timeout=10).stdout.strip()
    return Path(out)


def check_context(directory: Path, session_id: str | None, repo: Path | None,
                  now: datetime, stale_minutes: int, ignore: tuple[str, ...] = ()) -> str | None:
    if not session_id:
        return None
    bound = find_by_session(directory, session_id)
    if bound is None:
        return None
    return staleness_line(bound, repo or _repo_root(directory), now, stale_minutes, ignore)


# --- Sweep: day close -----------------------------------------------------------

@dataclass(frozen=True)
class Item:
    map_id: str
    section: str  # "Open" | "Parked"
    text: str


class StaleItems(Exception):
    """The open lines changed between listing them and sweeping them."""


# A line that wikilinks a note that exists already has a home: its thread lives
# in that note, so the sweep leaves it out of the inbox (operator, 2026-12-11).
# An unresolved link (a typo, a note not written yet) gives no home, so that
# line is still swept: a thread is never dropped on a guess. Resolution is by
# exact vault path, else by a unique file name (case-insensitive), as Obsidian
# resolves a bare [[name]]. Folders a reader never shows don't resolve.
_WIKILINK = re.compile(r"(!?)\[\[([^\]]+)\]\]")
_HIDDEN = {"_backup", "Private"}


def link_resolver(vault: Path):
    """target -> note id (vault path without .md) or None."""
    ids = []
    for path in vault.rglob("*.md"):
        rel = path.relative_to(vault)
        if any(p.startswith(".") or p in _HIDDEN or p.startswith("_backup") for p in rel.parts[:-1]):
            continue
        if not rel.name.startswith("."):
            ids.append(rel.with_suffix("").as_posix())
    exact = set(ids)
    by_stem: dict[str, list[str]] = {}
    for i in ids:
        by_stem.setdefault(i.rsplit("/", 1)[-1].lower(), []).append(i)

    def resolve(raw: str) -> str | None:
        target = raw[:-3] if raw.endswith(".md") else raw
        if target in exact:
            return target
        hits = by_stem.get(target.rsplit("/", 1)[-1].lower(), [])
        return hits[0] if len(hits) == 1 else None
    return resolve


def is_linked(text: str, resolve) -> bool:
    """True when the line wikilinks (not embeds) at least one note that exists."""
    for bang, inner in _WIKILINK.findall(text):
        target = inner.split("|", 1)[0].split("#", 1)[0].strip()
        if not bang and target and resolve(target):
            return True
    return False


def _items_from(maps: list[tuple[Path, SessionMap]], resolve=None) -> list[Item]:
    """With resolve, linked lines are left out (they stay with their notes)."""
    items = []
    for p, m in reversed(maps):  # oldest map first
        for section in ("Open", "Parked"):
            items += [Item(p.stem, section, t) for t in m.sections.get(section, [])
                      if resolve is None or not is_linked(t, resolve)]
    return items


def open_items(directory: Path, vault: Path | None = None) -> list[Item]:
    """Open and Parked lines across all open maps: oldest map first, Open before
    Parked, file order within each. The operator sees this list numbered from 1.
    With vault, lines that link an existing note are left out."""
    return _items_from(list_open(directory), link_resolver(vault) if vault else None)


def items_fingerprint(items: list[Item]) -> str:
    """Short hash of the listed items, so a sweep can refuse if they changed
    since the operator chose which numbers to skip."""
    joined = "\n".join(f"{i.map_id}\t{i.section}\t{i.text}" for i in items)
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()[:12]


def inbox_line(item: Item, now: datetime) -> str:
    """One inbox entry: "- [YYYY-MM-DD HH:MM] text", the bracketed form of the
    marlin-adr-056 inbox contract. Map items are single lines already; any
    stray line break is flattened so an entry can never span two lines."""
    text = re.sub(r"[\r\n]+", " ", item.text)
    return f"- [{now.strftime(TIME_FMT)}] [map {item.map_id}] {text}\n"


def sweep(directory: Path, inbox: Path, now: datetime, skip: set[int],
          expect: str | None = None, vault: Path | None = None) -> int:
    """Append every item not in skip (1-based) to the inbox, then close the maps
    those items came from. Reads the maps once, so a map started mid-sweep is
    left open, not closed unswept. With expect, refuses (StaleItems) if the items
    no longer match what the operator was shown. The inbox is appended to, never
    rewritten; lines are written before maps close, so a crash can duplicate a
    line but never lose one."""
    maps = list_open(directory)
    items = _items_from(maps, link_resolver(vault) if vault else None)
    if expect is not None and items_fingerprint(items) != expect:
        raise StaleItems("the open lines changed since they were listed")
    lines = [inbox_line(it, now) for n, it in enumerate(items, 1) if n not in skip]
    if lines:
        existing = inbox.read_text(encoding="utf-8") if inbox.exists() else ""
        with open(inbox, "a", encoding="utf-8") as f:
            if existing and not existing.endswith("\n"):
                f.write("\n")
            f.writelines(lines)
    for p, _ in maps:
        close_map(p, now)
    return len(lines)


# --- Command line ----------------------------------------------------------------

PROG = "session_map.py"


def _hook_session_id(stdin_text: str) -> str | None:
    """Session id from Claude Code's hook JSON, or None if absent, unparsable, or unsafe."""
    try:
        data = json.loads(stdin_text) if stdin_text.strip() else {}
    except ValueError:
        return None
    sid = data.get("session_id") if isinstance(data, dict) else None
    return sid if isinstance(sid, str) and valid_session_id(sid) else None


def run_prefix(directory: Path, lmf: str) -> str:
    """A command the assistant can paste and run: the script from the framework's
    main, in a fresh private temp dir, under python3 -I (isolated mode keeps a
    planted module next to the script from shadowing the standard library)."""
    return (f'f=$(mktemp -d)/{PROG} && git -C {shlex.quote(lmf)} show '
            f'main:features/session_map/{PROG} > "$f" && python3 -I "$f" '
            f'--dir {shlex.quote(str(directory))}')


def start_context(directory: Path, session_id: str | None, lmf: str,
                  now: datetime | None = None, ignore: tuple[str, ...] = ()) -> str:
    """What the start hook tells the assistant."""
    sid = f" --session-id {session_id}" if session_id else ""
    run = run_prefix(directory, lmf)
    new_cmd = f'{run} new --assistant "<name>"{sid}'
    if session_id:
        bound = find_by_session(directory, session_id)
        if bound is not None:
            line = (f"Session map: continuing {bound.stem} ({bound}). "
                    "Keep it current per the session-map convention.")
            try:
                behind = staleness_line(bound, _repo_root(directory), now or datetime.now(), ignore=ignore)
            except Exception:  # noqa: BLE001 - the start notice must not depend on git
                behind = None
            return f"{line}\n{behind}" if behind else line
    maps = list_open(directory)
    if not maps:
        return f"Session map: none open. Start one silently at the first substantive exchange: {new_cmd}"
    lines = ["Session map: open maps exist. Ask the operator once: continue one, or start new?"]
    lines += [summary_line(m) for _, m in maps]
    lines.append(f"Bind with: {run} bind <MAP_ID>{sid}")
    lines.append(f"New with: {new_cmd}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog=PROG, description="Session map: one Markdown map per chat.")
    ap.add_argument("--dir", required=True, type=Path, help="the instance's maps directory")
    ap.add_argument("--lmf", default=str(Path.home() / "git" / "lmf"),
                    help="framework checkout, used in the commands start prints")
    ap.add_argument("--now", help='override the clock, "YYYY-MM-DD HH:MM" (tests)')
    sub = ap.add_subparsers(dest="cmd", required=True)
    p_start = sub.add_parser("start", help="start-hook context; reads optional hook JSON on stdin")
    p_new = sub.add_parser("new", help="create the next map for today")
    p_new.add_argument("--assistant", required=True)
    p_new.add_argument("--session-id")
    p_bind = sub.add_parser("bind", help="bind a session to an open map")
    p_bind.add_argument("map_id")
    p_bind.add_argument("--session-id", required=True)
    p_check = sub.add_parser("check", help="per-prompt hook: one line if the bound map is behind the work")
    p_check.add_argument("--repo", type=Path, help="instance repo (default: the one holding --dir)")
    p_check.add_argument("--stale-minutes", type=int, default=30)
    for p in (p_start, p_check):
        p.add_argument("--ignore", action="append", default=[], metavar="PATH",
                       help="path in the repo whose changes aren't session work (repeatable)")
    p_items = sub.add_parser("items", help="list open lines for the closing sweep")
    p_items.add_argument("--vault", type=Path, help="vault root: lines linking an existing note are left out")
    p_sweep = sub.add_parser("sweep", help="send open lines to the inbox and close all open maps")
    p_sweep.add_argument("--vault", type=Path, help="vault root: lines linking an existing note are left out")
    p_sweep.add_argument("--inbox", required=True, type=Path)
    p_sweep.add_argument("--skip", default="", help="comma-separated item numbers to leave out")
    p_sweep.add_argument("--expect", required=True, help="the fingerprint printed by items")
    args = ap.parse_args(argv)
    now = datetime.strptime(args.now, TIME_FMT) if args.now else datetime.now()

    if args.cmd == "start":
        # Never block a session: any failure becomes a one-line notice and exit 0.
        try:
            print(start_context(args.dir, _hook_session_id(sys.stdin.read()), args.lmf, now, tuple(args.ignore)))
        except Exception as e:  # noqa: BLE001 - deliberate catch-all for a hook
            print(f"Session map: unavailable ({e})")
        return 0

    if args.cmd == "check":
        # A per-prompt hook: silent when current, one line when behind, never fails the turn.
        try:
            line = check_context(args.dir, _hook_session_id(sys.stdin.read()), args.repo,
                                 now, args.stale_minutes, tuple(args.ignore))
            if line:
                print(line)
        except Exception as e:  # noqa: BLE001 - deliberate catch-all for a hook
            print(f"Session map check: unavailable ({e})")
        return 0

    if args.cmd == "new":
        print(create_next(args.dir, now, args.assistant, args.session_id))
        return 0

    if args.cmd == "bind":
        if not valid_map_id(args.map_id) or not valid_session_id(args.session_id):
            print("bind: invalid map id or session id", file=sys.stderr)
            return 2
        path = args.dir / f"{args.map_id}.md"
        if path not in [p for p, _ in list_open(args.dir)]:
            print(f"bind: no open map {args.map_id}", file=sys.stderr)
            return 2
        bind_session(path, args.session_id, now)
        print(path)
        return 0

    if args.cmd == "items":
        items = open_items(args.dir, args.vault)
        for n, it in enumerate(items, 1):
            print(f"{n}. [{it.map_id}] ({it.section}) {it.text}")
        print(f"fingerprint: {items_fingerprint(items)}")
        return 0

    if args.cmd == "sweep":
        try:
            skip = {int(x) for x in args.skip.split(",") if x.strip()}
        except ValueError:
            print("sweep: --skip takes numbers like 1,3", file=sys.stderr)
            return 2
        closing = len(list_open(args.dir))
        try:
            written = sweep(args.dir, args.inbox, now, skip, expect=args.expect, vault=args.vault)
        except StaleItems:
            print("sweep: the open lines changed since they were listed; run items again",
                  file=sys.stderr)
            return 2
        print(f"swept {written} lines, closed {closing} maps")
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
