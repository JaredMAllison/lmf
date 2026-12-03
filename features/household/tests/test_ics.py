from datetime import date, datetime

import pytest

from household.events import Event
from tests.conftest import requires_icalendar

pytestmark = requires_icalendar

TZ = "America/Los_Angeles"


def make(**kw):
    base = dict(path=None, uid="u1@household", title="Trash night", start=date(2026, 5, 1),
                end=date(2026, 5, 2), all_day=True, location="", description="",
                rrule="", status="confirmed", sync_conflict=False)
    base.update(kw)
    return Event(**base)


def fields_of(event):
    return {k: getattr(event, k) for k in ("uid", "title", "start", "end", "all_day",
                                           "location", "description", "rrule", "status")}


def roundtrip(event):
    from household.ics import event_to_ics, ics_to_fields
    return ics_to_fields(event_to_ics(event, TZ), TZ)


def test_round_trip_all_day():
    e = make(location="Garage", description="Bins out", rrule="FREQ=WEEKLY;BYDAY=TH")
    assert roundtrip(e) == fields_of(e)


def test_round_trip_timed():
    e = make(start=datetime(2026, 7, 4, 18, 0), end=datetime(2026, 7, 4, 20, 30), all_day=False,
             title="Cookout", status="cancelled")
    assert roundtrip(e) == fields_of(e)


def test_round_trip_dst_edge():
    e = make(start=datetime(2026, 3, 8, 1, 30), end=datetime(2026, 3, 8, 3, 30), all_day=False)
    assert roundtrip(e) == fields_of(e)


def test_round_trip_no_end():
    e = make(end=None)
    assert roundtrip(e)["end"] is None


def test_timed_event_has_vtimezone_and_tzid():
    from household.ics import event_to_ics
    data = event_to_ics(make(start=datetime(2026, 3, 8, 1, 30), end=datetime(2026, 3, 8, 3, 30),
                             all_day=False), TZ)
    assert b"BEGIN:VTIMEZONE" in data and b"TZID=America/Los_Angeles" in data
    assert b"PRODID:-//LMF household//EN" in data


def test_phone_all_day_to_timed():
    from household.ics import ics_to_fields
    data = (b"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//x//EN\r\nBEGIN:VEVENT\r\nUID:u1\r\n"
            b"DTSTART;TZID=America/New_York:20260501T120000\r\n"
            b"DTEND;TZID=America/New_York:20260501T130000\r\nSUMMARY:Lunch\r\n"
            b"END:VEVENT\r\nEND:VCALENDAR\r\n")
    f = ics_to_fields(data, TZ)
    assert f["all_day"] is False
    assert f["start"] == datetime(2026, 5, 1, 9, 0)
    assert f["end"] == datetime(2026, 5, 1, 10, 0)


def test_utc_event_converted_to_local():
    from household.ics import ics_to_fields
    data = (b"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//x//EN\r\nBEGIN:VEVENT\r\nUID:u1\r\n"
            b"DTSTART:20260701T190000Z\r\nSUMMARY:Call\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n")
    f = ics_to_fields(data, TZ)
    assert f["start"] == datetime(2026, 7, 1, 12, 0)
    assert f["end"] is None
    assert f["location"] == "" and f["description"] == "" and f["rrule"] == ""
    assert f["status"] == "confirmed"


def test_unparseable_ics_raises():
    from household.ics import IcsError, ics_to_fields
    with pytest.raises(IcsError):
        ics_to_fields(b"this is not a calendar", TZ)


def test_no_master_vevent_raises():
    from household.ics import IcsError, ics_to_fields
    data = (b"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//x//EN\r\nBEGIN:VEVENT\r\nUID:u1\r\n"
            b"RECURRENCE-ID:20260701T190000Z\r\nDTSTART:20260701T190000Z\r\nSUMMARY:x\r\n"
            b"END:VEVENT\r\nEND:VCALENDAR\r\n")
    with pytest.raises(IcsError):
        ics_to_fields(data, TZ)


def test_unmodelled_rrule_passes_through():
    from household.ics import ics_to_fields
    data = (b"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//x//EN\r\nBEGIN:VEVENT\r\nUID:u1\r\n"
            b"DTSTART;VALUE=DATE:20260501\r\nRRULE:FREQ=BOGUS\r\nSUMMARY:x\r\n"
            b"END:VEVENT\r\nEND:VCALENDAR\r\n")
    assert ics_to_fields(data, TZ)["rrule"] == "FREQ=BOGUS"


EXISTING = (
    b"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//Phone//EN\r\n"
    b"BEGIN:VEVENT\r\nUID:u1@household\r\nDTSTART:20260706T170000Z\r\nDTEND:20260706T180000Z\r\n"
    b"SUMMARY:Old title\r\nRRULE:FREQ=WEEKLY\r\nEXDATE:20260713T170000Z\r\n"
    b"ATTENDEE;CN=Bob:mailto:bob@example.com\r\nX-APPLE-TRAVEL-ADVISORY-BEHAVIOR:AUTOMATIC\r\n"
    b"LOCATION:Old place\r\nDESCRIPTION:Old desc\r\nSEQUENCE:4\r\n"
    b"BEGIN:VALARM\r\nACTION:DISPLAY\r\nTRIGGER:-PT15M\r\nDESCRIPTION:Reminder\r\nEND:VALARM\r\n"
    b"END:VEVENT\r\n"
    b"BEGIN:VEVENT\r\nUID:u1@household\r\nRECURRENCE-ID:20260720T170000Z\r\n"
    b"DTSTART:20260720T190000Z\r\nDTEND:20260720T200000Z\r\nSUMMARY:Moved instance\r\n"
    b"END:VEVENT\r\nEND:VCALENDAR\r\n"
)


def test_note_edit_preserves_unknown_properties():
    from icalendar import Calendar

    from household.ics import event_to_ics
    e = make(uid="u1@household", title="New title", start=datetime(2026, 7, 6, 10, 0),
             end=datetime(2026, 7, 6, 11, 0), all_day=False, rrule="FREQ=WEEKLY",
             location="", description="")
    out = event_to_ics(e, TZ, existing=EXISTING)
    cal = Calendar.from_ical(out)
    vevents = [c for c in cal.walk("VEVENT")]
    assert len(vevents) == 2
    master = next(v for v in vevents if "RECURRENCE-ID" not in v)
    override = next(v for v in vevents if "RECURRENCE-ID" in v)
    assert str(master["SUMMARY"]) == "New title"
    assert master["SEQUENCE"] == 5
    assert "LAST-MODIFIED" in master
    assert "LOCATION" not in master and "DESCRIPTION" not in master
    assert "EXDATE" in master and "ATTENDEE" in master
    assert "X-APPLE-TRAVEL-ADVISORY-BEHAVIOR" in master
    assert len(master.walk("VALARM")) == 1
    assert str(override["SUMMARY"]) == "Moved instance"
    assert override["DTSTART"].dt.hour == 19
    assert "SEQUENCE" not in override
    assert cal["PRODID"] == "-//Phone//EN"


def test_existing_without_sequence_gets_one():
    from icalendar import Calendar

    from household.ics import event_to_ics
    data = (b"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//x//EN\r\nBEGIN:VEVENT\r\nUID:u1\r\n"
            b"DTSTART;VALUE=DATE:20260501\r\nSUMMARY:x\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n")
    out = event_to_ics(make(uid="u1"), TZ, existing=data)
    assert Calendar.from_ical(out).walk("VEVENT")[0]["SEQUENCE"] == 1


def test_existing_without_master_raises():
    from household.ics import IcsError, event_to_ics
    data = (b"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//x//EN\r\nBEGIN:VEVENT\r\nUID:u1\r\n"
            b"RECURRENCE-ID:20260701T190000Z\r\nDTSTART:20260701T190000Z\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n")
    with pytest.raises(IcsError):
        event_to_ics(make(uid="u1"), TZ, existing=data)


UTC_RECURRING = (
    b"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//Phone//EN\r\n"
    b"BEGIN:VEVENT\r\nUID:u1@household\r\nDTSTART:20261112T170000Z\r\nDTEND:20261112T180000Z\r\n"
    b"SUMMARY:Old\r\nRRULE:FREQ=WEEKLY\r\nEXDATE:20261119T170000Z\r\nEND:VEVENT\r\n"
    b"BEGIN:VEVENT\r\nUID:u1@household\r\nRECURRENCE-ID:20261126T170000Z\r\n"
    b"DTSTART:20261126T190000Z\r\nDTEND:20261126T200000Z\r\nSUMMARY:Moved\r\nEND:VEVENT\r\n"
    b"END:VCALENDAR\r\n"
)


def _note_from(data):
    from household.ics import ics_to_fields
    f = ics_to_fields(data, TZ)
    return make(**f)


def test_title_edit_leaves_utc_dtstart_untouched():
    from icalendar import Calendar

    from household.ics import event_to_ics
    e = _note_from(UTC_RECURRING)
    e.title = "New"
    out = event_to_ics(e, TZ, existing=UTC_RECURRING).replace(b"\r\n ", b"")
    assert b"DTSTART:20261112T170000Z" in out and b"DTEND:20261112T180000Z" in out
    assert b"EXDATE:20261119T170000Z" in out
    assert b"RECURRENCE-ID:20261126T170000Z" in out
    assert b"BEGIN:VTIMEZONE" not in out
    master = next(v for v in Calendar.from_ical(out).walk("VEVENT") if "RECURRENCE-ID" not in v)
    assert str(master["SUMMARY"]) == "New"


def test_title_edit_keeps_unparseable_rrule():
    from household.ics import event_to_ics
    data = (b"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//x//EN\r\nBEGIN:VEVENT\r\nUID:u1\r\n"
            b"DTSTART;VALUE=DATE:20260501\r\nRRULE:FREQ=BOGUS\r\nSUMMARY:x\r\n"
            b"END:VEVENT\r\nEND:VCALENDAR\r\n")
    e = _note_from(data)
    e.title = "y"
    out = event_to_ics(e, TZ, existing=data)  # must not raise
    assert b"SUMMARY:y" in out


def test_time_change_on_recurring_master_documented_behavior():
    """Ruling R2-4: a note-side time change moves DTSTART but orphans EXDATE/RECURRENCE-ID."""
    from household.ics import event_to_ics
    e = _note_from(UTC_RECURRING)
    e.start = datetime(2026, 11, 12, 11, 0)
    e.end = datetime(2026, 11, 12, 12, 0)
    out = event_to_ics(e, TZ, existing=UTC_RECURRING).replace(b"\r\n ", b"")
    assert b"DTSTART;TZID=America/Los_Angeles:20261112T110000" in out
    assert b"EXDATE:20261119T170000Z" in out
    assert b"RECURRENCE-ID:20261126T170000Z" in out


def test_vtimezone_covers_later_years():
    from icalendar import Calendar

    from household.ics import event_to_ics
    e = make(start=datetime(2026, 11, 12, 10, 0), end=datetime(2026, 11, 12, 11, 0),
             all_day=False, rrule="FREQ=WEEKLY")
    cal = Calendar.from_ical(event_to_ics(e, TZ))
    vtz = cal.walk("VTIMEZONE")[0]
    # Transitions in force at July 2027 (local naive 2027-07-01 12:00): latest DTSTART before it.
    best = max((c for c in vtz.subcomponents if c["DTSTART"].dt <= datetime(2027, 7, 1, 12, 0)),
               key=lambda c: c["DTSTART"].dt)
    assert best["TZOFFSETTO"].td.total_seconds() == -7 * 3600


def test_dtend_replaces_duration_on_write():
    from household.ics import event_to_ics
    data = (b"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//x//EN\r\nBEGIN:VEVENT\r\nUID:u1\r\n"
            b"DTSTART:20260701T190000Z\r\nDURATION:PT1H\r\nSUMMARY:x\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n")
    e = _note_from(data)
    assert e.end == datetime(2026, 7, 1, 13, 0)
    e.end = datetime(2026, 7, 1, 14, 0)
    out = event_to_ics(e, TZ, existing=data)
    assert b"DURATION" not in out and b"DTEND" in out
    # unchanged end leaves DURATION alone
    e2 = _note_from(data)
    assert b"DURATION:PT1H" in event_to_ics(e2, TZ, existing=data)
