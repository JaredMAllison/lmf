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
import fcntl
import hashlib
import json
import os
import re
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Literal

from .errors import CalSyncError, EventError, MassVanishError  # noqa: F401  (re-exported)
from .events import Event, _parse, write_event
from .ics import IcsError, event_to_ics, ics_to_fields, master_last_modified, master_sequence

SYNCED = ("uid", "title", "start", "end", "all_day", "location", "description",
          "rrule", "status")
STATE_NAME = ".sync-state.json"
UNTITLED = "(untitled)"
MASS_VANISH_MIN = 3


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
    # (title, uid) pairs parallel to the title lists above, so the run log can name the exact
    # event even when titles repeat.
    pairs: dict = field(default_factory=dict, repr=False)
    # UIDs left untouched this run (unreadable, duplicate, in conflict, or rejected). A
    # pulled-deletion marker entry for one of these has not been consumed yet (I2).
    skipped: set = field(default_factory=set, repr=False)
    # (title, uid) of events the calendar changed (or deleted) while our push ran: our .ics
    # write for them did not land, and the next run reconciles them (R2-17).
    changed_during_push: list = field(default_factory=list, repr=False)
    # uid -> note title for every note reconcile read, so later messages can name events.
    titles: dict = field(default_factory=dict, repr=False)

    def add(self, kind: str, event) -> None:
        getattr(self, kind).append(event.title)
        self.pairs.setdefault(kind, []).append((event.title, event.uid))


@dataclass
class _Ics:
    path: Path
    data: bytes
    fields: dict
    seq: int = 0          # the master's SEQUENCE: tells a stale copy from a newer one
    lm: str | None = None  # the master's LAST-MODIFIED (UTC ISO): the tie-break (R2-19)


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


def seq_of(data: bytes) -> int:
    """SEQUENCE of the master VEVENT in raw .ics bytes (0 if absent). Falls back to the first
    SEQUENCE line when the file cannot be parsed."""
    try:
        return master_sequence(data)
    except IcsError:
        pass
    text = data.replace(b"\r\n ", b"").replace(b"\n ", b"").decode("utf-8", "replace")
    m = re.search(r"^SEQUENCE:\s*(\d+)", text, re.M)
    return int(m.group(1)) if m else 0


def lm_of(data: bytes) -> str | None:
    """LAST-MODIFIED of the master VEVENT as a UTC ISO string, or None if absent/unreadable."""
    try:
        value = master_last_modified(data)
    except IcsError:
        return None
    return value.isoformat() if value else None


PULLED_NAME = ".pulled-deletions.json"


def load_pulled(vault: Path) -> dict[str, dict]:
    """Marker of .ics files vdirsyncer deleted locally on the calendar's behalf, by name.
    Unreadable or malformed means empty (fail closed: nothing gets exempted)."""
    p = Path(vault) / "Events" / PULLED_NAME
    try:
        items = json.loads(p.read_text(encoding="utf-8"))["pulled"]
        return {i["name"]: i for i in items if isinstance(i.get("name"), str)}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {}


def prune_pulled(vault: Path) -> None:
    """A marker entry is valid only while its file is still absent. If vdirsyncer brought the
    file back, a later loss of it is a real local loss and must not be exempt."""
    vault = Path(vault)
    pulled = load_pulled(vault)
    if not pulled and not (vault / "Events" / PULLED_NAME).exists():
        return
    folder = vault / "Events" / ".ics"
    keep = [e for n, e in pulled.items() if not (folder / n).exists()]
    if not keep:
        clear_pulled(vault)
    elif len(keep) != len(pulled):
        _atomic_write(vault / "Events" / PULLED_NAME,
                      (json.dumps({"pulled": keep}, indent=2) + "\n").encode("utf-8"))


def record_pulled(vault: Path, names: set[str]) -> None:
    vault = Path(vault)
    state = _load_state(vault)
    by_name = {(e.get("ics") or uid_safe(u) + ".ics"): u for u, e in state.items()}
    pulled = load_pulled(vault)
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    for n in sorted(names):
        pulled.setdefault(n, {"name": n, "uid": by_name.get(n), "at": now})
    _atomic_write(vault / "Events" / PULLED_NAME,
                  (json.dumps({"pulled": list(pulled.values())}, indent=2) + "\n").encode("utf-8"))


def clear_pulled(vault: Path, keep_uids=()) -> None:
    """Drop the marker once its deletions are consumed. Entries whose UID reconcile skipped
    this run (a note in conflict, unreadable, ...) are kept: that deletion has not been
    applied yet, and without its entry every later run would refuse on the missing file."""
    vault = Path(vault)
    keep_uids = set(keep_uids)
    keep = [e for e in load_pulled(vault).values() if e.get("uid") in keep_uids]
    if keep:
        _atomic_write(vault / "Events" / PULLED_NAME,
                      (json.dumps({"pulled": keep}, indent=2) + "\n").encode("utf-8"))
        return
    try:
        (vault / "Events" / PULLED_NAME).unlink()
    except FileNotFoundError:
        pass


def forget_pulled(vault: Path, uid: str, name: str | None = None) -> None:
    """Drop the marker entries for one event (by UID, or by its calendar file name). After a
    resolve the seat's choice stands: a later loss of that event's .ics is a local loss, not
    the calendar's deletion (R-2)."""
    vault = Path(vault)
    pulled = load_pulled(vault)
    keep = [e for n, e in pulled.items() if e.get("uid") != uid and n != name]
    if len(keep) == len(pulled):
        return
    if keep:
        _atomic_write(vault / "Events" / PULLED_NAME,
                      (json.dumps({"pulled": keep}, indent=2) + "\n").encode("utf-8"))
    else:
        clear_pulled(vault)


LOCK_NAME = ".sync.lock"


@contextmanager
def sync_lock(vault: Path):
    """Exclusive, non-blocking lock on Events/.sync.lock for the length of a sync or resolve.
    The timer and a hand-run sync must never interleave their reads and writes. The kernel
    drops the lock when the process ends, so a crash never leaves it stuck."""
    folder = Path(vault) / "Events"
    folder.mkdir(parents=True, exist_ok=True)
    with open(folder / LOCK_NAME, "a") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise CalSyncError("another calendar sync is running; try again when it finishes") \
                from None
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def ics_snapshot(vault: Path) -> dict[str, str]:
    """{file name: sha256} of Events/.ics, to see what vdirsyncer's push changed."""
    folder = Path(vault) / "Events" / ".ics"
    return {p.name: sha(p.read_bytes()) for p in folder.glob("*.ics")
            if not p.name.startswith(".")}


def settle_push(report: SyncReport, pre_state: dict, before: dict, after: dict) -> list[str]:
    """R2-17. The push is a full two-way vdirsyncer sync, so a phone edit made after our pull
    can land in Events/.ics during it ("b wins" copies it over our write). For each file the
    push changed, put that UID's pre-reconcile state entry back (or drop a new one), so the
    next run sees what really changed: both sides -> conflict, calendar only -> adopted. A
    file the push deleted is returned, for the pulled-deletions marker, so the next run
    cancels the note instead of refusing on a missing file. Mutates report; pure otherwise."""
    entries = {**pre_state, **report.state}
    by_name = {(e.get("ics") or uid_safe(u) + ".ics"): u for u, e in entries.items()}
    changed = sorted(n for n in before if n in after and after[n] != before[n])
    vanished = sorted(n for n in before if n not in after)
    titles = {**report.titles, **{u: t for pairs in report.pairs.values() for t, u in pairs}}
    for name in changed + vanished:
        uid = by_name.get(name)
        if uid is None:
            continue
        new = report.state.pop(uid, None)
        if uid in pre_state:
            seq = max(_old_seq(pre_state[uid]), _old_seq(new))   # R2-14: never lower the floor
            report.state[uid] = {**pre_state[uid], "seq": seq}
        title = titles.get(uid) or Path((new or pre_state.get(uid, {})).get("note", name)).stem
        report.changed_during_push.append((title, uid))
        report.warnings.append(f"{title!r} was {'changed' if name in changed else 'deleted'} "
                               "on the calendar during the push; the next sync will "
                               "reconcile it")
        if "ics_written" in report.pairs:
            report.pairs["ics_written"] = [p for p in report.pairs["ics_written"] if p[1] != uid]
            report.ics_written = [t for t, _ in report.pairs["ics_written"]]
    return vanished


def conflicted_owners(vault: Path, names: list[str]) -> list[str]:
    """Titles of notes in conflict whose recorded calendar file is among `names`."""
    vault = Path(vault)
    state = _load_state(vault)
    names = set(names)
    notes, _ = load_notes_tolerant(vault)
    return [n.title for n in notes if n.sync_conflict and n.uid in state
            and (state[n.uid].get("ics") or uid_safe(n.uid) + ".ics") in names]


def save_seq_floor(vault: Path, new_state: dict) -> None:
    """After a failed push: keep the old state but remember the SEQUENCEs already written to
    Events/.ics, so a later rewrite is still strictly newer than anything we put there."""
    vault = Path(vault)
    state = _load_state(vault)
    changed = False
    for uid, e in new_state.items():
        if uid in state and _old_seq(e) > _old_seq(state[uid]):
            state[uid] = {**state[uid], "seq": _old_seq(e)}
            changed = True
    if changed:
        _save_state(vault, state)


def load_state(vault: Path) -> dict:
    return _load_state(Path(vault))


def save_state(vault: Path, state: dict) -> None:
    _save_state(Path(vault), state)


def check_local_integrity(vault: Path) -> list[str]:
    """Names of recorded .ics files that are missing from Events/.ics.

    vdirsyncer treats a local deletion as a real one and pushes it to the calendar, so this
    runs before it, and in every sync mode. Only names in the pulled-deletions marker (files
    vdirsyncer itself removed on the calendar's behalf) are exempt. A cancelled note's calendar copy may legitimately be gone.
    """
    vault = Path(vault)
    state = _load_state(vault)
    notes, _ = load_notes_tolerant(vault)
    cancelled = {e.uid for e in notes if e.status == "cancelled"}
    pulled = load_pulled(vault)
    folder = vault / "Events" / ".ics"
    missing = []
    for uid, e in sorted(state.items()):
        if e["ics_hash"] is None or uid in cancelled:
            continue
        name = e.get("ics") or uid_safe(uid) + ".ics"
        if not (folder / name).is_file() and name not in pulled:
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
            found.append(_Ics(p, data, fields, seq_of(data), lm_of(data)))
        except (IcsError, OSError) as e:
            errors.append((p, str(e)))
    return found, errors


def _write_ics(vault: Path, event: Event, tz: str, found: _Ics | None,
               min_seq: int = 0) -> tuple[bytes, Path]:
    data = event_to_ics(event, tz, found.data if found else None, min_seq)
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


def _old_seq(old: dict | None) -> int:
    """The rewrite floor (R2-14): the highest SEQUENCE we have written, landed or not."""
    seq = (old or {}).get("seq", 0)
    return seq if isinstance(seq, int) and not isinstance(seq, bool) else 0


def _synced_seq(old: dict) -> int:
    """SEQUENCE of the last copy both sides agreed on (R2-18's stale-copy floor). Unlike the
    rewrite floor it never counts a write that did not land, so a phone edit that keeps
    SEQUENCE is not mistaken for a stale copy. Older state entries lack it: use the floor."""
    seq = old.get("synced_seq")
    return seq if isinstance(seq, int) and not isinstance(seq, bool) else _old_seq(old)


def _stale_reason(i: _Ics, old: dict) -> str | None:
    """Why the calendar copy is older than the last synced one, or None if it is not (R2-18,
    R2-19). A lower SEQUENCE is stale. With SEQUENCE tied, an earlier LAST-MODIFIED is stale,
    but only when both sides have one: absent data never raises a conflict."""
    floor = _synced_seq(old)
    if i.seq < floor:
        return f"SEQUENCE {i.seq} < {floor}"
    synced_lm = old.get("synced_lm")
    if i.seq == floor and isinstance(synced_lm, str) and i.lm:
        try:
            if datetime.fromisoformat(i.lm) < datetime.fromisoformat(synced_lm):
                return f"LAST-MODIFIED {i.lm} < {synced_lm}"
        except ValueError:
            return None
    return None


def _rel(vault: Path, path: Path) -> str:
    return path.relative_to(vault).as_posix()


def _entry(vault: Path, note_path: Path, fields: dict, ics_bytes: bytes,
           ics_path: Path) -> dict:
    seq = seq_of(ics_bytes)
    return {"note": _rel(vault, note_path), "note_hash": note_hash(fields),
            "ics_hash": sha(ics_bytes), "ics": ics_path.name, "seq": seq,
            "synced_seq": seq, "synced_lm": lm_of(ics_bytes)}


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

    report.titles = {ev.uid: ev.title for ev in note_list}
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
            report.skipped.add(uid)
            if old is not None:
                new_state[uid] = old
            continue
        try:
            entry = _sync_one(vault, tz, uid, n, i, old, report)
        except (EventError, IcsError) as e:
            report.warnings.append(f"skipped {uid}: {e}")
            report.skipped.add(uid)
            entry = old
        if entry is not None:
            # SEQUENCE only ever rises: a calendar copy that overwrote ours with a lower
            # value must not lower the floor for our next rewrite.
            if old is not None and "seq" in entry:
                entry = {**entry, "seq": max(entry["seq"], _old_seq(old))}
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
            report.add("notes_created", note)
        else:
            report.add("notes_recreated", note)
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
            report.add("cancelled", n)
        data, ipath = _write_ics(vault, n, tz, None, _old_seq(old))
        report.add("ics_written", n)
        return _entry(vault, n.path, nf, data, ipath)

    if_ = canon(i.fields)
    if old is None:
        if nf == if_:
            return _entry(vault, n.path, nf, i.data, i.path)
        write_event(vault, replace(n, sync_conflict=True))
        report.add("conflicts", n)
        return None

    # Which side changed is judged on synced fields only: a phone touching an alarm or
    # re-serializing the file is not an edit.
    note_changed = note_hash(nf) != old["note_hash"]
    ics_changed = note_hash(if_) != old["note_hash"]
    if note_changed and ics_changed:
        if nf == if_:  # also covers a run interrupted after one side was written
            return _entry(vault, n.path, nf, i.data, i.path)
        write_event(vault, replace(n, sync_conflict=True))
        report.add("conflicts", n)
        return old
    if note_changed:
        data, ipath = _write_ics(vault, n, tz, i, _old_seq(old))
        report.add("ics_written", n)
        return _entry(vault, n.path, nf, data, ipath)
    stale = _stale_reason(i, old) if ics_changed and nf != if_ else None
    if stale:
        # R2-18/R2-19: older than the last synced copy, so a stale copy (a git restore, an
        # old backup), not an edit. Never let it silently win: keep both, as a conflict.
        write_event(vault, replace(n, sync_conflict=True))
        report.add("conflicts", n)
        report.warnings.append(f"the calendar copy of {n.title!r} is an older copy than the "
                               f"last sync ({stale}); kept the note, flagged as a conflict")
        return old
    if ics_changed and nf != if_:
        n = _parse(write_event(vault, _event_from(i.fields, n.path)))
        report.add("notes_updated", n)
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
        data, ipath = _write_ics(vault, note, tz, i, _old_seq(state.get(n.uid)))
    else:
        if i is None:
            if any(e.get("uid") == n.uid for e in load_pulled(vault).values()):
                raise CalSyncError(
                    f"the calendar deleted {n.title!r}, so there is no calendar copy to keep; "
                    f"`calendar resolve {n.title!r} --keep note` puts it back on the calendar")
            raise CalSyncError(f"no calendar copy of {n.title!r} to keep")
        note = _parse(write_event(vault, _event_from(i.fields, n.path)))
        data, ipath = i.data, i.path
    old_entry = state.get(n.uid)
    state[n.uid] = _entry(vault, note.path, note_fields(note), data, ipath)
    state[n.uid]["seq"] = max(state[n.uid]["seq"], _old_seq(old_entry))
    _save_state(vault, state)
    forget_pulled(vault, n.uid, ipath.name)
