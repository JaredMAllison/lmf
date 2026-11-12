"""Translate one event note <-> one .ics file.

Notes are the truth, but a phone may have added alarms, attendees, exceptions and
overrides the note does not model. So a note-side edit updates the existing master VEVENT
in place (only the properties the note owns) and leaves everything else untouched.

Text arriving via ics_to_fields is data: it is not validated here (the note layer quotes it
safely). IcsError is raised only for unparseable data or a calendar with no master VEVENT."""
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from icalendar import Calendar, Event as VEvent, Timezone, TimezoneDaylight, TimezoneStandard
from icalendar.prop import vRecur

from .events import Event

PRODID = "-//LMF household//EN"


class IcsError(Exception):
    pass


def _zone(tz: str) -> ZoneInfo:
    try:
        return ZoneInfo(tz)
    except (ZoneInfoNotFoundError, ValueError) as e:
        raise IcsError(f"unknown time zone {tz!r}") from e


def _parse(data: bytes) -> Calendar:
    try:
        cal = Calendar.from_ical(data)
    except Exception as e:  # icalendar raises ValueError and friends on bad input
        raise IcsError(f"unparseable calendar data: {e}") from e
    if not isinstance(cal, Calendar):
        raise IcsError("not a VCALENDAR")
    return cal


def _master(cal: Calendar, uid: str | None = None):
    for comp in cal.walk("VEVENT"):
        if "RECURRENCE-ID" in comp:
            continue
        if uid is None or str(comp.get("UID", "")) == uid:
            return comp
    raise IcsError("calendar has no master VEVENT" + (f" for uid {uid!r}" if uid else ""))


def _local(value, zone: ZoneInfo) -> datetime:
    """A DATE-TIME as naive local time in `zone`. Floating (naive) values are taken as local."""
    if value.tzinfo is None:
        return value.replace(second=0, microsecond=0)
    return value.astimezone(zone).replace(tzinfo=None, second=0, microsecond=0)


def _when(prop, zone: ZoneInfo):
    value = prop.dt
    if isinstance(value, datetime):
        return _local(value, zone)
    return value


_RRULE_ERR = "Error in recurrence rule: "


def _unparsed_rrule(comp) -> str:
    """icalendar drops an RRULE it cannot parse and records its text in comp.errors; pass
    that text through (validation happens elsewhere)."""
    for name, message in getattr(comp, "errors", []):
        if name == "RRULE" and message.startswith(_RRULE_ERR):
            return message[len(_RRULE_ERR):]
    return ""


def ics_to_fields(data: bytes, tz: str) -> dict:
    zone = _zone(tz)
    master = _master(_parse(data))
    if "DTSTART" not in master:
        raise IcsError("master VEVENT has no DTSTART")
    start = _when(master["DTSTART"], zone)
    end = _when(master["DTEND"], zone) if "DTEND" in master else None
    rrule = master.get("RRULE")
    rrule_text = rrule.to_ical().decode() if rrule is not None else _unparsed_rrule(master)
    return {
        "uid": str(master.get("UID", "")),
        "title": str(master.get("SUMMARY", "")),
        "start": start,
        "end": end,
        "all_day": not isinstance(start, datetime),
        "location": str(master.get("LOCATION", "")),
        "description": str(master.get("DESCRIPTION", "")),
        "rrule": rrule_text,
        "status": "cancelled" if str(master.get("STATUS", "")).upper() == "CANCELLED"
                  else "confirmed",
    }


def _offset_text(delta: timedelta) -> str:
    secs = int(delta.total_seconds())
    sign = "-" if secs < 0 else "+"
    secs = abs(secs)
    return f"{sign}{secs // 3600:02d}{secs % 3600 // 60:02d}"


def _vtimezone(tz: str, year: int) -> Timezone:
    """Minimal VTIMEZONE from zoneinfo, covering `year` (icalendar 5.0.11 has no
    Timezone.from_tzinfo). Each offset change becomes a one-off STANDARD or DAYLIGHT
    component; a zone with no change that year gets a single STANDARD."""
    zone = ZoneInfo(tz)
    vtz = Timezone()
    vtz.add("TZID", tz)
    day = datetime(year, 1, 1, tzinfo=timezone.utc)
    prev = day.astimezone(zone)
    changes = []
    # Scan hourly across the year: transitions land on arbitrary hours, 8760 cheap lookups.
    for h in range(1, 366 * 24 + 1):
        cur = (day + timedelta(hours=h)).astimezone(zone)
        if cur.utcoffset() != prev.utcoffset():
            changes.append((prev, cur))
        prev = cur
    if not changes:
        std = TimezoneStandard()
        off = prev.utcoffset()
        std.add("DTSTART", datetime(1970, 1, 1))
        std.add("TZOFFSETFROM", off)
        std.add("TZOFFSETTO", off)
        std.add("TZNAME", prev.tzname())
        vtz.add_component(std)
        return vtz
    for before, after in changes:
        comp = TimezoneDaylight() if after.dst() else TimezoneStandard()
        # DTSTART is the transition instant expressed in the offset in effect before it.
        comp.add("DTSTART", after.astimezone(timezone(before.utcoffset())).replace(tzinfo=None))
        comp.add("TZOFFSETFROM", before.utcoffset())
        comp.add("TZOFFSETTO", after.utcoffset())
        comp.add("TZNAME", after.tzname())
        vtz.add_component(comp)
    return vtz


def _has_vtimezone(cal: Calendar, tz: str) -> bool:
    return any(str(c.get("TZID", "")) == tz for c in cal.walk("VTIMEZONE"))


def _set(comp, name: str, value) -> None:
    if name in comp:
        del comp[name]
    comp.add(name, value)


def _set_when(comp, name: str, value, zone: ZoneInfo) -> None:
    if isinstance(value, datetime):
        value = value.replace(tzinfo=zone)
    _set(comp, name, value)


def _apply(comp, event: Event, zone: ZoneInfo) -> None:
    _set(comp, "SUMMARY", event.title)
    _set_when(comp, "DTSTART", event.start, zone)
    if event.end is None:
        comp.pop("DTEND", None)
    else:
        _set_when(comp, "DTEND", event.end, zone)
    for name, value in (("LOCATION", event.location), ("DESCRIPTION", event.description)):
        if value:
            _set(comp, name, value)
        else:
            comp.pop(name, None)
    if event.rrule:
        try:
            _set(comp, "RRULE", vRecur.from_ical(event.rrule))
        except Exception as e:
            raise IcsError(f"invalid rrule {event.rrule!r}: {e}") from e
    else:
        comp.pop("RRULE", None)
    _set(comp, "STATUS", "CANCELLED" if event.status == "cancelled" else "CONFIRMED")
    _set(comp, "LAST-MODIFIED", datetime.now(timezone.utc).replace(microsecond=0))
    try:
        seq = int(comp.get("SEQUENCE", 0))
    except (TypeError, ValueError):
        seq = 0
    _set(comp, "SEQUENCE", seq + 1)


def event_to_ics(event: Event, tz: str, existing: bytes | None = None) -> bytes:
    zone = _zone(tz)
    if existing is not None:
        cal = _parse(existing)
        comp = _master(cal, event.uid)
    else:
        cal = Calendar()
        cal.add("PRODID", PRODID)
        cal.add("VERSION", "2.0")
        comp = VEvent()
        comp.add("UID", event.uid)
        comp.add("DTSTAMP", datetime.now(timezone.utc).replace(microsecond=0))
        cal.add_component(comp)
    _apply(comp, event, zone)
    if isinstance(event.start, datetime) and not _has_vtimezone(cal, tz):
        cal.subcomponents.insert(0, _vtimezone(tz, event.start.year))
    return cal.to_ical()
