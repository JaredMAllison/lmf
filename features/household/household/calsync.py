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
UNTITLED = "(untitled)"
MASS_VANISH_MIN = 3


class CalSyncError(Exception):
    pass


class MassVanishError(CalSyncError):
    """Many events vanished from the calendar folder at once; --force lifts this guard."""


@dataclass
class SyncReport:
    notes_created: list[str] = field(default_factory=list)
    notes_updated: list[str] = field(default_factory=list)
    ics_written: list[str] = field(default_factory=list)
    cancelled: list[str] = field(default_factory=list)
    conflicts: list[str] = field(default_factory=list)
    notes_recreated: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    # The state reconcile computed. Saved by reconcile itself unless save=False, in which case
    # the caller saves it (save_state) once the calendar push has succeeded.
    state: dict = field(default_factory=dict, repr=False)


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


def _norm_rrule(text: str) -> str:
    parts = [p for p in (text or "").split(";") if p]
    return ";".join(sorted(parts, key=lambda p: p.split("=", 1)[0].upper()))


def canon(fields: dict) -> dict:
    """The synced fields only, dates as ISO strings, so both sides compare and hash alike.
    RRULE parts are order-normalized and an empty title reads as the placeholder note
    creation uses, so an inexact round trip never looks like an edit."""
    out = {k: _iso(fields.get(k)) for k in SYNCED}
    out["rrule"] = _norm_rrule(out["rrule"])
    out["title"] = out["title"] or UNTITLED
    return out


def note_fields(event: Event) -> dict:
    return canon({k: getattr(event, k) for k in SYNCED})


def note_hash(fields: dict) -> str:
    text = json.dumps(canon(fields), sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _event_from(fields: dict, path: Path | None) -> Event:
    if not fields["uid"].strip():
        raise EventError("calendar event has no UID")
    return Event(path=path, uid=fields["uid"], title=fields["title"] or UNTITLED,
                 start=fields["start"], end=fields["end"], all_day=fields["all_day"],
                 location=fields["location"], description=fields["description"],
                 rrule=fields["rrule"], status=fields["status"], sync_conflict=False)


# ---------- I/O ----------

def _atomic_write(path: Path, data: bytes, exclusive: bool = False) -> None:
    """exclusive: raise FileExistsError rather than replace an existing file."""
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=".calsync-")
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o664 & ~_umask())
        if exclusive:
            os.link(tmp, path)
            tmp.unlink()
        else:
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
    for key, e in data.items():
        if not (isinstance(e, dict) and isinstance(e.get("note"), str)
                and isinstance(e.get("note_hash"), str)
                and (e.get("ics_hash") is None or isinstance(e.get("ics_hash"), str))
                and "ics_hash" in e
                and (e.get("ics") is None or isinstance(e.get("ics"), str))):
            raise CalSyncError(f"{p}: malformed sync state entry for {key!r}")
    return data


def _save_state(vault: Path, state: dict) -> None:
    _atomic_write(vault / "Events" / STATE_NAME,
                  (json.dumps(state, indent=2, sort_keys=True) + "\n").encode("utf-8"))


def save_state(vault: Path, state: dict) -> None:
    _save_state(Path(vault), state)


def check_local_integrity(vault: Path) -> list[str]:
    """Names of recorded .ics files that are missing from Events/.ics.

    vdirsyncer treats a local deletion as a real one and pushes it to the calendar, so this
    runs before it. A cancelled note's calendar copy may legitimately be gone.
    """
    vault = Path(vault)
    state = _load_state(vault)
    notes, _ = load_notes_tolerant(vault)
    cancelled = {e.uid for e in notes if e.status == "cancelled"}
    folder = vault / "Events" / ".ics"
    missing = []
    for uid, e in sorted(state.items()):
        if e["ics_hash"] is None or uid in cancelled:
            continue
        name = e.get("ics") or uid_safe(uid) + ".ics"
        if not (folder / name).is_file():
            missing.append(name)
    return missing


def _salvage_uid(path: Path, pattern: str) -> str | None:
    try:
        raw = path.read_bytes()
    except OSError:
        return None
    m = re.search(pattern, raw.decode("utf-8", "replace"), re.MULTILINE | re.IGNORECASE)
    return m.group(1).strip().strip("'\"") if m else None


def load_notes_tolerant(vault: Path):
    """Like events.load_events, but a bad note is reported, not raised.
    Returns (events, [(path, message, recovered_uid_or_None)])."""
    folder = Path(vault) / "Events"
    events, errors = [], []
    if folder.is_dir():
        for p in sorted(folder.glob("*.md")):
            if p.name.startswith(("_", ".")):
                continue
            try:
                events.append(_parse(p))
            except (EventError, UnicodeDecodeError, OSError) as e:
                errors.append((p, str(e), _salvage_uid(p, r"^uid:\s*(.+)$")))
    return events, errors


def _load_ics(vault: Path, tz: str, known: int = 0):
    """known: how many events the state file knows. A missing folder with known events is
    an error (never "everything was deleted"); with none it is created."""
    folder = vault / "Events" / ".ics"
    if not folder.is_dir():
        if known:
            raise CalSyncError(f"calendar folder {folder} is missing; refusing to treat "
                               f"{known} known events as deleted")
        folder.mkdir(parents=True, exist_ok=True)
    found, errors = [], []
    for p in sorted(folder.glob("*.ics")):
        if p.name.startswith("."):
            continue
        try:
            data = p.read_bytes()
            fields = ics_to_fields(data, tz)
            if not fields["uid"].strip():
                raise IcsError("event has no UID")
            found.append(_Ics(p, data, fields))
        except (IcsError, OSError) as e:
            errors.append((p, str(e)))
    return found, errors


def _write_ics(vault: Path, event: Event, tz: str, found: _Ics | None) -> tuple[bytes, Path]:
    data = event_to_ics(event, tz, found.data if found else None)
    if found:
        _atomic_write(found.path, data)
        return data, found.path
    folder = vault / "Events" / ".ics"
    path = folder / f"{uid_safe(event.uid)}.ics"
    try:
        _atomic_write(path, data, exclusive=True)
    except FileExistsError:  # another uid, or an unreadable file, holds the name: keep it
        digest = hashlib.sha256(event.uid.encode("utf-8")).hexdigest()[:8]
        path = folder / f"{uid_safe(event.uid)}-{digest}.ics"
        _atomic_write(path, data, exclusive=True)
    return data, path


def _rel(vault: Path, path: Path) -> str:
    return path.relative_to(vault).as_posix()


def _entry(vault: Path, note_path: Path, fields: dict, ics_bytes: bytes,
           ics_path: Path) -> dict:
    return {"note": _rel(vault, note_path), "note_hash": note_hash(fields),
            "ics_hash": sha(ics_bytes), "ics": ics_path.name}


# ---------- reconcile ----------

def reconcile(vault: Path, tz: str, *, force: bool = False, save: bool = True) -> SyncReport:
    vault = Path(vault)
    report = SyncReport()
    state = _load_state(vault)
    note_list, note_errors = load_notes_tolerant(vault)
    ics_list, ics_errors = _load_ics(vault, tz, known=len(state))

    blocked: set[str] = set()
    for path, msg, uid in note_errors:
        report.warnings.append(f"skipped unreadable note {path.name}: {msg}")
        if uid:
            blocked.add(uid)
        blocked.update(u for u, e in state.items() if e.get("note") == _rel(vault, path))
    for path, msg in ics_errors:
        report.warnings.append(f"skipped unreadable calendar file {path.name}: {msg}")
        uid = _salvage_uid(path, r"^UID:(.+)$")
        if uid:
            blocked.add(uid)
        blocked.update(u for u, e in state.items()
                       if e.get("ics") == path.name or uid_safe(u) + ".ics" == path.name)

    notes: dict[str, Event] = {}
    for ev in note_list:
        if ev.uid in notes:
            report.warnings.append(f"skipped duplicate uid {ev.uid} in "
                                   f"{notes[ev.uid].path.name} and {ev.path.name}")
            blocked.add(ev.uid)
        else:
            notes[ev.uid] = ev
    icss: dict[str, _Ics] = {}
    for item in ics_list:
        uid = item.fields["uid"]
        if uid in icss:
            report.warnings.append(f"skipped duplicate uid {uid} in "
                                   f"{icss[uid].path.name} and {item.path.name}")
            blocked.add(uid)
        else:
            icss[uid] = item

    vanished = [u for u, e in state.items() if u in notes and u not in icss
                and u not in blocked and e["ics_hash"] is not None
                and notes[u].status != "cancelled"]
    if (len(vanished) > MASS_VANISH_MIN and len(vanished) * 2 > len(state)
            and not force):
        raise MassVanishError(f"{len(vanished)} of {len(state)} known events vanished from the "
                           f"calendar folder; refusing to cancel them")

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

    report.state = new_state
    if save:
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
        note = _parse(path)
        if old is None:
            report.notes_created.append(note.title)
        else:
            report.notes_recreated.append(note.title)
            report.warnings.append(f"note for {note.title!r} was deleted; recreated it "
                                   f"from the calendar")
        return _entry(vault, path, note_fields(note), i.data, i.path)

    nf = note_fields(n)

    if i is None:  # note only
        if old is not None and n.status == "cancelled":
            # A phone deleting a cancelled event is final (R2-8): no churn.
            return {**old, "note": _rel(vault, n.path), "ics_hash": None}
        if old is not None and old["ics_hash"] is not None:
            # Seen on the calendar before, now gone: the calendar deleted it.
            n = _parse(write_event(vault, replace(n, status="cancelled")))
            nf = note_fields(n)
            report.cancelled.append(n.title)
        data, ipath = _write_ics(vault, n, tz, None)
        report.ics_written.append(n.title)
        return _entry(vault, n.path, nf, data, ipath)

    if_ = canon(i.fields)
    if old is None:
        if nf == if_:
            return _entry(vault, n.path, nf, i.data, i.path)
        write_event(vault, replace(n, sync_conflict=True))
        report.conflicts.append(n.title)
        return None

    # Which side changed is judged on synced fields only: a phone touching an alarm or
    # re-serializing the file is not an edit.
    note_changed = note_hash(nf) != old["note_hash"]
    ics_changed = note_hash(if_) != old["note_hash"]
    if note_changed and ics_changed:
        if nf == if_:  # also covers a run interrupted after one side was written
            return _entry(vault, n.path, nf, i.data, i.path)
        write_event(vault, replace(n, sync_conflict=True))
        report.conflicts.append(n.title)
        return old
    if note_changed:
        data, ipath = _write_ics(vault, n, tz, i)
        report.ics_written.append(n.title)
        return _entry(vault, n.path, nf, data, ipath)
    if ics_changed and nf != if_:
        n = _parse(write_event(vault, _event_from(i.fields, n.path)))
        report.notes_updated.append(n.title)
        nf = note_fields(n)
    return _entry(vault, n.path, nf, i.data, i.path)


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
        note = _parse(write_event(vault, replace(n, sync_conflict=False)))
        data, ipath = _write_ics(vault, note, tz, i)
    else:
        if i is None:
            raise CalSyncError(f"no calendar copy of {n.title!r} to keep")
        note = _parse(write_event(vault, _event_from(i.fields, n.path)))
        data, ipath = i.data, i.path
    state[n.uid] = _entry(vault, note.path, note_fields(note), data, ipath)
    _save_state(vault, state)
