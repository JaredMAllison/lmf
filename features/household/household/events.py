"""Event notes: markdown with YAML frontmatter, the source of truth for the calendar.

Frontmatter is always produced by yaml.safe_dump, so free text (which may come from a
phone) is quoted safely and can never add a key or end the frontmatter. Rewriting an
existing note replaces only the frontmatter; the body is carried over byte-for-byte.
Naive datetimes are local time in Config.timezone. An all-day `end` is exclusive, iCalendar
style: a one-day event on Nov 20 has end 2026-11-21, or no end."""
import os
import re
import tempfile
import unicodedata
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml
from dateutil.rrule import rrulestr

from household.errors import EventError  # noqa: F401  (re-exported)

DATE_FMT = "%Y-%m-%d"
DATETIME_FMT = "%Y-%m-%d %H:%M"
STATUSES = ("confirmed", "cancelled")


@dataclass
class Event:
    path: Path | None
    uid: str
    title: str
    start: date | datetime
    end: date | datetime | None
    all_day: bool
    location: str
    description: str
    rrule: str
    status: str
    sync_conflict: bool


def new_uid() -> str:
    return f"{uuid.uuid4()}@household"


def format_when(value: date | datetime) -> str:
    return value.strftime(DATETIME_FMT) if isinstance(value, datetime) else value.isoformat()


def parse_when(value, field: str, path) -> date | datetime:
    """'YYYY-MM-DD' -> date, 'YYYY-MM-DD HH:MM' -> naive datetime. Also accepts the values
    YAML itself produces when a hand-edited note leaves the field unquoted."""
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            raise EventError(f"{path}: {field} must be local time without a zone offset")
        return value.replace(second=0, microsecond=0)
    if isinstance(value, date):
        return value
    text = str(value).strip()
    for fmt, kind in ((DATE_FMT, "date"), (DATETIME_FMT, "datetime")):
        try:
            parsed = datetime.strptime(text, fmt)
        except ValueError:
            continue
        return parsed.date() if kind == "date" else parsed
    raise EventError(f"{path}: {field} is not YYYY-MM-DD or YYYY-MM-DD HH:MM: {value!r}")


def check_span(start, end, path) -> None:
    if end is None:
        return
    if isinstance(start, datetime) != isinstance(end, datetime):
        raise EventError(f"{path}: start and end must both be dates or both be date-times")
    if end < start:
        raise EventError(f"{path}: end {format_when(end)} is before start {format_when(start)}")


def _split_frontmatter(text: str, path) -> tuple[str, str]:
    """Return (frontmatter text, everything after the closing fence line)."""
    m = re.match(r"---\r?\n(.*?\r?\n)?---[ \t]*(\r?\n|$)", text, re.DOTALL)
    if not m:
        raise EventError(f"{path}: no frontmatter")
    return m.group(1) or "", text[m.end():]


def _parse(path: Path) -> Event:
    text = path.read_bytes().decode("utf-8")
    fm, _ = _split_frontmatter(text, path)
    try:
        data = yaml.safe_load(fm) or {}
    except yaml.YAMLError as e:
        raise EventError(f"{path}: unreadable frontmatter: {e}") from e
    if not isinstance(data, dict):
        raise EventError(f"{path}: frontmatter must be a mapping")
    for key in ("uid", "title", "start"):
        if data.get(key) in (None, ""):
            raise EventError(f"{path}: missing field {key!r}")
    status = str(data.get("status") or "confirmed")
    if status not in STATUSES:
        raise EventError(f"{path}: unknown status {status!r}; use one of: {', '.join(STATUSES)}")
    start = parse_when(data["start"], "start", path)
    end = None if data.get("end") in (None, "") else parse_when(data["end"], "end", path)
    check_span(start, end, path)
    all_day = not isinstance(start, datetime)
    if "all_day" in data and data["all_day"] is not all_day:
        raise EventError(f"{path}: all_day does not match the form of start")
    check_rrule(str(data.get("rrule") or ""), start, path)
    return Event(path=path, uid=str(data["uid"]), title=str(data["title"]), start=start,
                 end=end, all_day=all_day, location=str(data.get("location") or ""),
                 description=str(data.get("description") or ""),
                 rrule=str(data.get("rrule") or ""), status=status,
                 sync_conflict=data.get("sync_conflict") is True)


def load_events(vault: Path) -> list[Event]:
    folder = Path(vault) / "Events"
    if not folder.is_dir():
        return []
    return [_parse(p) for p in sorted(folder.glob("*.md")) if not p.name.startswith(("_", "."))]


def _fields(event: Event) -> dict:
    check_span(event.start, event.end, event.path or event.title)
    return {
        "type": "event", "uid": event.uid, "title": event.title,
        "start": format_when(event.start),
        "end": "" if event.end is None else format_when(event.end),
        "all_day": not isinstance(event.start, datetime),
        "location": event.location, "description": event.description,
        "rrule": event.rrule, "status": event.status,
    }


def _dump(data: dict) -> str:
    """Dump, then prove the result reads back identical. allow_unicode keeps accents readable
    but PyYAML mangles NEL and the line/paragraph separators; fall back to escaping."""
    for unicode_ok in (True, False):
        text = yaml.safe_dump(data, sort_keys=False, allow_unicode=unicode_ok,
                              default_flow_style=False, width=10**6)
        if yaml.safe_load(text) == data:
            return text
    raise EventError("event text cannot be stored in frontmatter without changing it")


def validate_event_text(value: str, field: str, *, multiline: bool = False,
                        max_len: int = 200, required: bool = True) -> str:
    """Calendar-specific free-text check (event text never reaches the journal, so the
    ledger's validate_text does not apply)."""
    text = (value or "").strip()
    if required and not text:
        raise EventError(f"{field} must not be empty")
    if len(text) > max_len:
        raise EventError(f"{field} is longer than {max_len} characters")
    allowed = "\n\t" if multiline else ""
    for c in text:
        if c not in allowed and unicodedata.category(c) in ("Cc", "Zl", "Zp"):
            raise EventError(f"{field} contains a control character")
    return text


_UTC_UNTIL = re.compile(r"(UNTIL=)(\d{8}T\d{6})Z", re.IGNORECASE)


def parse_rrule(rrule: str, start, tz: str | None = None):
    """Parse an RRULE against a naive local start. Phone calendars send UNTIL in UTC
    ("...Z"), which dateutil refuses beside a naive dtstart; convert it to local naive
    time in `tz` (UTC wall time when tz is unknown, which only matters for validation)."""
    dtstart = start if isinstance(start, datetime) else datetime.combine(start, datetime.min.time())

    def local(m):
        utc = datetime.strptime(m.group(2), "%Y%m%dT%H%M%S").replace(tzinfo=timezone.utc)
        if tz:
            utc = utc.astimezone(ZoneInfo(tz))
        return m.group(1) + utc.strftime("%Y%m%dT%H%M%S")

    return rrulestr(_UTC_UNTIL.sub(local, rrule), dtstart=dtstart)


def check_rrule(rrule: str, start, path) -> None:
    """Reject an RRULE dateutil cannot parse against this start."""
    if not rrule:
        return
    try:
        parse_rrule(rrule, start)
    except (ValueError, TypeError, KeyError) as e:
        raise EventError(f"{path}: invalid rrule {rrule!r}: {e}") from e


def slugify(title: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", title.casefold()).strip("-")[:60].strip("-")
    return slug or "event"


def _atomic_write(path: Path, text: str, mode: int | None, exclusive: bool) -> None:
    """Write via a same-dir temp file. exclusive: fail with FileExistsError rather than
    replace an existing note (os.link refuses to overwrite)."""
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=".event-", suffix=".md")
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, mode if mode is not None else 0o664 & ~_umask())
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


def write_event(vault: Path, event: Event) -> Path:
    """Create Events/<slug>.md, or, when event.path exists, rewrite only its frontmatter."""
    if not str(event.uid).strip():
        raise EventError("event has no uid")
    fields = _fields(event)
    if event.path is not None and event.path.exists():
        path = event.path
        text = path.read_bytes().decode("utf-8")
        fm, body = _split_frontmatter(text, path)
        try:
            data = yaml.safe_load(fm) or {}
        except yaml.YAMLError as e:
            raise EventError(f"{path}: unreadable frontmatter: {e}") from e
        if not isinstance(data, dict):
            raise EventError(f"{path}: frontmatter must be a mapping")
        data.update(fields)
        if event.sync_conflict:
            data["sync_conflict"] = True
        else:
            data.pop("sync_conflict", None)
        _atomic_write(path, "---\n" + _dump(data) + "---\n" + body,
                      path.stat().st_mode & 0o7777, exclusive=False)
        return path
    if event.sync_conflict:
        fields["sync_conflict"] = True
    folder = Path(vault) / "Events"
    folder.mkdir(parents=True, exist_ok=True)
    text = "---\n" + _dump(fields) + "---\n\n"
    base = slugify(event.title)
    n = 1
    while True:
        path = folder / (f"{base}.md" if n == 1 else f"{base}-{n}.md")
        try:
            _atomic_write(path, text, None, exclusive=True)
            return path
        except FileExistsError:
            n += 1
