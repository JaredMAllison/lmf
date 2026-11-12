"""Three-way reconcile of event notes and the local .ics folder against a last-synced state.

Notes (Events/*.md) are the truth; Events/.ics/ is the folder vdirsyncer mirrors to the
calendar service. Events/.sync-state.json records, per UID, the note path and the hashes of
both sides as of the last successful sync, so we can tell which side changed. Nothing is ever
deleted: a calendar-side deletion cancels the note, a hand-deleted note is recreated from the
calendar copy (with a warning), and when both sides changed the note is flagged
`sync_conflict` and left for `resolve`.

Failure policy: the state file is written once, atomically, and last, only if every note and
.ics write succeeded (an OSError propagates and the old state stays). A file that cannot be
parsed, or a UID whose write is rejected as invalid, is skipped with a warning and its state
entry is carried over unchanged, so one bad file never blocks the rest (ruling R2-3)."""
import hashlib
import json
import os
import re
import tempfile
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from pathlib import Path
from typing import Literal

from .events import Event, EventError, _parse, write_event
from .ics import IcsError, event_to_ics, ics_to_fields

SYNCED = ("uid", "title", "start", "end", "all_day", "location", "description",
          "rrule", "status")
STATE_NAME = ".sync-state.json"


class CalSyncError(Exception):
    pass


@dataclass
class SyncReport:
    notes_created: list[str] = field(default_factory=list)
    notes_updated: list[str] = field(default_factory=list)
    ics_written: list[str] = field(default_factory=list)
    cancelled: list[str] = field(default_factory=list)
    conflicts: list[str] = field(default_factory=list)
    notes_recreated: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


@dataclass
class _Ics:
    path: Path
    data: bytes
    fields: dict


# ---------- small pure helpers ----------

def uid_safe(uid: str) -> str:
    return re.sub(r"[^A-Za-z0-9@._-]", "_", uid)


def _iso(value) -> str:
    if value is None:
        return ""
    return value.isoformat() if isinstance(value, (date, datetime)) else value


def canon(fields: dict) -> dict:
    """The synced fields only, dates as ISO strings, so both sides compare and hash alike."""
    return {k: _iso(fields.get(k)) for k in SYNCED}


def note_fields(event: Event) -> dict:
    return canon({k: getattr(event, k) for k in SYNCED})


def note_hash(fields: dict) -> str:
    text = json.dumps(canon(fields), sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _event_from(fields: dict, path: Path | None, base: Event | None = None) -> Event:
    return Event(path=path, uid=fields["uid"], title=fields["title"] or "(untitled)",
                 start=fields["start"], end=fields["end"], all_day=fields["all_day"],
                 location=fields["location"], description=fields["description"],
                 rrule=fields["rrule"], status=fields["status"], sync_conflict=False)


# ---------- I/O ----------

def _atomic_write(path: Path, data: bytes) -> None:
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=".calsync-")
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o664 & ~_umask())
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def _umask() -> int:
    old = os.umask(0)
    os.umask(old)
    return old


def _load_state(vault: Path) -> dict:
    p = vault / "Events" / STATE_NAME
    if not p.exists():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("not an object")
    except (ValueError, UnicodeDecodeError) as e:
        raise CalSyncError(f"{p}: unreadable sync state: {e}") from e
    return data


def _save_state(vault: Path, state: dict) -> None:
    _atomic_write(vault / "Events" / STATE_NAME,
                  (json.dumps(state, indent=2, sort_keys=True) + "\n").encode("utf-8"))


def _salvage_uid(raw: bytes, pattern: str) -> str | None:
    m = re.search(pattern, raw.decode("utf-8", "replace"), re.MULTILINE | re.IGNORECASE)
    return m.group(1).strip().strip("'\"") if m else None


def load_notes_tolerant(vault: Path):
    """Like events.load_events, but a bad note is reported, not raised.
    Returns (events, [(path, message)])."""
    folder = Path(vault) / "Events"
    events, errors = [], []
    if folder.is_dir():
        for p in sorted(folder.glob("*.md")):
            if p.name.startswith(("_", ".")):
                continue
            try:
                events.append(_parse(p))
            except (EventError, UnicodeDecodeError, OSError) as e:
                errors.append((p, str(e)))
    return events, errors


def _load_ics(vault: Path, tz: str):
    folder = vault / "Events" / ".ics"
    folder.mkdir(parents=True, exist_ok=True)
    found, errors = [], []
    for p in sorted(folder.glob("*.ics")):
        if p.name.startswith("."):
            continue
        data = p.read_bytes()
        try:
            found.append(_Ics(p, data, ics_to_fields(data, tz)))
        except IcsError as e:
            errors.append((p, str(e)))
    return found, errors


def _write_ics(vault: Path, event: Event, tz: str, found: _Ics | None) -> bytes:
    data = event_to_ics(event, tz, found.data if found else None)
    path = found.path if found else vault / "Events" / ".ics" / f"{uid_safe(event.uid)}.ics"
    _atomic_write(path, data)
    return data


def _rel(vault: Path, path: Path) -> str:
    return path.relative_to(vault).as_posix()


def _entry(vault: Path, note_path: Path, fields: dict, ics_bytes: bytes) -> dict:
    return {"note": _rel(vault, note_path), "note_hash": note_hash(fields),
            "ics_hash": sha(ics_bytes)}


def _reload(path: Path) -> Event:
    return _parse(path)


# ---------- reconcile ----------

def reconcile(vault: Path, tz: str) -> SyncReport:
    vault = Path(vault)
    report = SyncReport()
    state = _load_state(vault)
    note_list, note_errors = load_notes_tolerant(vault)
    ics_list, ics_errors = _load_ics(vault, tz)

    blocked: set[str] = set()
    for path, msg in note_errors:
        report.warnings.append(f"skipped unreadable note {path.name}: {msg}")
        uid = _salvage_uid(path.read_bytes(), r"^uid:\s*(.+)$")
        if uid:
            blocked.add(uid)
        blocked.update(u for u, e in state.items() if e.get("note") == _rel(vault, path))
    for path, msg in ics_errors:
        report.warnings.append(f"skipped unreadable calendar file {path.name}: {msg}")
        uid = _salvage_uid(path.read_bytes(), r"^UID:(.+)$")
        if uid:
            blocked.add(uid)
        blocked.update(u for u in state if uid_safe(u) + ".ics" == path.name)

    notes: dict[str, Event] = {}
    for ev in note_list:
        if ev.uid in notes:
            report.warnings.append(f"skipped duplicate uid {ev.uid} in {ev.path.name}")
            blocked.add(ev.uid)
        else:
            notes[ev.uid] = ev
    icss: dict[str, _Ics] = {}
    for item in ics_list:
        uid = item.fields["uid"]
        if uid in icss:
            report.warnings.append(f"skipped duplicate uid {uid} in {item.path.name}")
            blocked.add(uid)
        else:
            icss[uid] = item

    new_state: dict = {}
    for uid in sorted(set(notes) | set(icss) | set(state)):
        old = state.get(uid)
        n, i = notes.get(uid), icss.get(uid)
        if uid in blocked or (n is not None and n.sync_conflict):
            if old is not None:
                new_state[uid] = old
            continue
        try:
            entry = _sync_one(vault, tz, uid, n, i, old, report)
        except (EventError, IcsError) as e:
            report.warnings.append(f"skipped {uid}: {e}")
            entry = old
        if entry is not None:
            new_state[uid] = entry

    _save_state(vault, new_state)
    return report


def _sync_one(vault, tz, uid, n: Event | None, i: _Ics | None, old, report) -> dict | None:
    if n is None and i is None:
        report.warnings.append(f"{uid}: gone from both the notes and the calendar; "
                               f"dropped its sync record")
        return None

    if n is None:  # calendar copy only
        ev = _event_from(i.fields, None)
        path = write_event(vault, ev)
        note = _reload(path)
        if old is None:
            report.notes_created.append(note.title)
        else:
            report.notes_recreated.append(note.title)
            report.warnings.append(f"note for {note.title!r} was deleted; recreated it "
                                   f"from the calendar")
        return _entry(vault, path, note_fields(note), i.data)

    nf = note_fields(n)

    if i is None:  # note only
        if old is not None and n.status != "cancelled":
            n = _reload(write_event(vault, replace(n, status="cancelled")))
            nf = note_fields(n)
            report.cancelled.append(n.title)
        data = _write_ics(vault, n, tz, None)
        report.ics_written.append(n.title)
        return _entry(vault, n.path, nf, data)

    if_ = canon(i.fields)
    if old is None or (note_hash(nf) != old["note_hash"] and sha(i.data) != old["ics_hash"]):
        # No history, or both sides changed. Equal content is not a conflict (it also
        # covers a run interrupted after one side was already written).
        if nf == if_:
            return _entry(vault, n.path, nf, i.data)
        write_event(vault, replace(n, sync_conflict=True))
        report.conflicts.append(n.title)
        return old

    note_changed = note_hash(nf) != old["note_hash"]
    ics_changed = sha(i.data) != old["ics_hash"]
    if note_changed:
        data = _write_ics(vault, n, tz, i)
        report.ics_written.append(n.title)
        return _entry(vault, n.path, nf, data)
    if ics_changed:
        if nf != if_:
            n = _reload(write_event(vault, _event_from(i.fields, n.path, n)))
            report.notes_updated.append(n.title)
            nf = note_fields(n)
        return _entry(vault, n.path, nf, i.data)
    return {**old, "note": _rel(vault, n.path)}


# ---------- resolve ----------

def resolve(vault: Path, query: str, keep: Literal["note", "calendar"], tz: str) -> None:
    vault = Path(vault)
    if keep not in ("note", "calendar"):
        raise CalSyncError("keep must be 'note' or 'calendar'")
    notes, _ = load_notes_tolerant(vault)
    q = query.casefold()
    hits = [e for e in notes if q == e.uid.casefold() or q in e.title.casefold()
            or q == e.path.stem.casefold()]
    exact = [e for e in hits if q == e.uid.casefold()]
    hits = exact or hits
    if not hits:
        raise CalSyncError(f"no event matches {query!r}")
    if len(hits) > 1:
        raise CalSyncError(f"{query!r} matches several events: "
                           + ", ".join(e.title for e in hits))
    n = hits[0]
    if not n.sync_conflict:
        raise CalSyncError(f"{n.title!r} is not in conflict")
    ics_list, _ = _load_ics(vault, tz)
    i = next((x for x in ics_list if x.fields["uid"] == n.uid), None)
    state = _load_state(vault)
    if keep == "note":
        note = _reload(write_event(vault, replace(n, sync_conflict=False)))
        data = _write_ics(vault, note, tz, i)
    else:
        if i is None:
            raise CalSyncError(f"no calendar copy of {n.title!r} to keep")
        note = _reload(write_event(vault, _event_from(i.fields, n.path, n)))
        data = i.data
    state[n.uid] = _entry(vault, note.path, note_fields(note), data)
    _save_state(vault, state)
