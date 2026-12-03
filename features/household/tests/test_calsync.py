import hashlib
import json
import os
import re
from dataclasses import replace
from datetime import datetime

import pytest

from household.events import Event, load_events, write_event
from tests.conftest import requires_icalendar

pytestmark = requires_icalendar

TZ = "America/Los_Angeles"


def make(**kw):
    base = dict(path=None, uid="u1@household", title="Block party",
                start=datetime(2026, 7, 4, 18, 0), end=datetime(2026, 7, 4, 20, 0),
                all_day=False, location="", description="", rrule="", status="confirmed",
                sync_conflict=False)
    base.update(kw)
    return Event(**base)


def add_note(vault, **kw):
    return write_event(vault, make(**kw))


def ics_path(vault, uid="u1@household"):
    return vault / "Events" / ".ics" / (re.sub(r"[^A-Za-z0-9@._-]", "_", uid) + ".ics")


def add_ics(vault, **kw):
    from household.ics import event_to_ics
    p = ics_path(vault, kw.get("uid", "u1@household"))
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(event_to_ics(make(**kw), TZ))
    return p


def phone_edit(path, **kw):
    """Edit an .ics the way a phone would: in place, via the same translator."""
    from household.ics import event_to_ics, ics_to_fields
    old = path.read_bytes()
    ev = make(**{**ics_to_fields(old, TZ), **kw})
    path.write_bytes(event_to_ics(ev, TZ, old))


def edit_note(path, **kw):
    ev = [e for e in load_events(path.parent.parent) if e.path == path][0]
    return write_event(path.parent.parent, replace(ev, **kw))


def sync(vault):
    from household.calsync import reconcile
    return reconcile(vault, TZ)


def state(vault):
    return json.loads((vault / "Events" / ".sync-state.json").read_text())


def note_of(vault, uid="u1@household"):
    from household.calsync import load_notes_tolerant
    return [e for e in load_notes_tolerant(vault)[0] if e.uid == uid][0]


def test_row_1_note_only_writes_ics(vault):
    add_note(vault)
    r = sync(vault)
    assert r.ics_written == ["Block party"]
    assert ics_path(vault).exists()
    s = state(vault)["u1@household"]
    assert s["note"] == "Events/block-party.md"
    assert s["ics_hash"] == hashlib.sha256(ics_path(vault).read_bytes()).hexdigest()


def test_row_2_ics_only_creates_note(vault):
    add_ics(vault, title="From phone")
    r = sync(vault)
    assert r.notes_created == ["From phone"]
    assert note_of(vault).title == "From phone"
    assert "u1@household" in state(vault)


def test_row_3_both_no_state_equal_adopts(vault):
    add_note(vault)
    add_ics(vault)
    r = sync(vault)
    assert not r.conflicts and not r.ics_written and not r.notes_updated
    assert "u1@household" in state(vault)


def test_row_3_both_no_state_different_conflicts(vault):
    add_note(vault)
    add_ics(vault, title="Other")
    r = sync(vault)
    assert r.conflicts == ["Block party"]
    assert note_of(vault).sync_conflict is True
    assert "u1@household" not in state(vault)


def test_row_4_note_only_changed_rewrites_ics(vault):
    p = add_note(vault)
    sync(vault)
    edit_note(p, title="Renamed")
    r = sync(vault)
    assert r.ics_written == ["Renamed"]
    assert b"SUMMARY:Renamed" in ics_path(vault).read_bytes()


def test_row_4_preserves_phone_only_properties(vault):
    p = add_note(vault)
    sync(vault)
    ip = ics_path(vault)
    ip.write_bytes(ip.read_bytes().replace(b"END:VEVENT", b"X-PHONE-COLOR:red\r\nEND:VEVENT"))
    sync(vault)  # I changed only; fields equal, no note write
    edit_note(p, title="Renamed")
    sync(vault)
    assert b"X-PHONE-COLOR:red" in ip.read_bytes()


def test_row_5_ics_only_changed_updates_note(vault):
    add_note(vault)
    sync(vault)
    phone_edit(ics_path(vault), title="Phone title", location="Park")
    r = sync(vault)
    assert r.notes_updated == ["Phone title"]
    n = note_of(vault)
    assert (n.title, n.location) == ("Phone title", "Park")


def test_row_5_preserves_body_and_extra_keys(vault):
    p = add_note(vault)
    p.write_text(p.read_text().replace("type: event\n", "type: event\nmood: festive\n")
                 + "My notes here\n")
    sync(vault)
    phone_edit(ics_path(vault), title="New")
    sync(vault)
    text = p.read_text()
    assert "mood: festive" in text and text.endswith("My notes here\n")


def test_row_6_both_changed_conflicts_and_keeps_both(vault):
    p = add_note(vault)
    sync(vault)
    before_state = state(vault)
    edit_note(p, title="Note side")
    phone_edit(ics_path(vault), title="Phone side")
    ics_before = ics_path(vault).read_bytes()
    r = sync(vault)
    assert r.conflicts == ["Note side"]
    n = note_of(vault)
    assert n.sync_conflict is True and n.title == "Note side"
    assert ics_path(vault).read_bytes() == ics_before
    assert state(vault) == before_state


def test_row_7_calendar_deleted_cancels_note_and_rewrites_ics(vault):
    add_note(vault)
    sync(vault)
    ics_path(vault).unlink()
    r = sync(vault)
    assert r.cancelled == ["Block party"]
    assert note_of(vault).status == "cancelled"
    assert b"STATUS:CANCELLED" in ics_path(vault).read_bytes()
    assert r.ics_written == ["Block party"]
    sync(vault)  # stable afterwards
    assert note_of(vault).status == "cancelled"


def test_row_8_note_deleted_is_recreated_with_warning(vault):
    p = add_note(vault)
    sync(vault)
    p.unlink()
    r = sync(vault)
    assert r.notes_recreated == ["Block party"]
    assert r.warnings and note_of(vault).title == "Block party"


def test_row_9_both_gone_drops_state(vault):
    p = add_note(vault)
    sync(vault)
    p.unlink()
    ics_path(vault).unlink()
    r = sync(vault)
    assert "u1@household" not in state(vault)
    assert r.warnings and load_events(vault) == []
    assert not ics_path(vault).exists()


def test_body_edit_does_not_sync(vault):
    p = add_note(vault)
    sync(vault)
    ics_before = ics_path(vault).read_bytes()
    p.write_text(p.read_text() + "More body text\n")
    r = sync(vault)
    assert not (r.ics_written or r.notes_updated or r.conflicts)
    assert ics_path(vault).read_bytes() == ics_before


def test_phone_named_file_is_matched_by_uid(vault):
    add_note(vault)
    sync(vault)
    ip = ics_path(vault)
    renamed = ip.with_name("ABCDEF-phone.ics")
    ip.rename(renamed)
    r = sync(vault)
    assert not r.cancelled and not renamed.with_name("u1@household.ics").exists()


def test_conflict_note_untouched_until_resolved(vault):
    p = add_note(vault)
    sync(vault)
    edit_note(p, title="Note side")
    phone_edit(ics_path(vault), title="Phone side")
    sync(vault)
    note_bytes, ics_bytes, st = p.read_bytes(), ics_path(vault).read_bytes(), state(vault)
    r = sync(vault)
    assert not (r.conflicts or r.ics_written or r.notes_updated or r.cancelled)
    assert (p.read_bytes(), ics_path(vault).read_bytes(), state(vault)) == (note_bytes, ics_bytes, st)


def _conflict(vault):
    p = add_note(vault)
    sync(vault)
    edit_note(p, title="Note side")
    phone_edit(ics_path(vault), title="Phone side")
    sync(vault)
    return p


def test_resolve_keep_note(vault):
    from household.calsync import resolve
    _conflict(vault)
    resolve(vault, "note side", "note", TZ)
    n = note_of(vault)
    assert n.sync_conflict is False and n.title == "Note side"
    assert b"SUMMARY:Note side" in ics_path(vault).read_bytes()
    r = sync(vault)
    assert not (r.conflicts or r.ics_written or r.notes_updated)


def test_resolve_keep_calendar(vault):
    from household.calsync import resolve
    _conflict(vault)
    resolve(vault, "u1@household", "calendar", TZ)
    n = note_of(vault)
    assert n.sync_conflict is False and n.title == "Phone side"
    r = sync(vault)
    assert not (r.conflicts or r.ics_written or r.notes_updated)


def test_resolve_unknown_or_unconflicted_raises(vault):
    from household.calsync import CalSyncError, resolve
    add_note(vault)
    sync(vault)
    with pytest.raises(CalSyncError):
        resolve(vault, "nothing like it", "note", TZ)
    with pytest.raises(CalSyncError):
        resolve(vault, "block", "note", TZ)


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores directory permissions")
def test_state_not_written_on_failure(vault):
    p = add_note(vault)
    sync(vault)
    before = (vault / "Events" / ".sync-state.json").read_bytes()
    phone_edit(ics_path(vault), title="Phone title")
    events = vault / "Events"
    events.chmod(0o555)
    try:
        with pytest.raises(OSError):
            sync(vault)
    finally:
        events.chmod(0o755)
    assert (vault / "Events" / ".sync-state.json").read_bytes() == before


def test_one_bad_file_does_not_block_others(vault):
    add_note(vault, uid="a@household", title="Alpha")
    add_note(vault, uid="b@household", title="Beta")
    sync(vault)
    note_b_before = state(vault)["b@household"]
    # corrupt Alpha's .ics (still carries its UID line), add a bad note and a bad stray .ics
    ap = ics_path(vault, "a@household")
    ap.write_bytes(b"BEGIN:VCALENDAR\r\nUID:a@household\r\nthis is not valid ical\r\n")
    (vault / "Events" / "broken.md").write_text("---\n: [unclosed\n---\n")
    (vault / "Events" / ".ics" / "junk.ics").write_bytes(b"\x00\x01garbage")
    add_note(vault, uid="c@household", title="Gamma")
    r = sync(vault)
    assert ics_path(vault, "c@household").exists()
    assert r.ics_written == ["Gamma"]
    joined = " ".join(r.warnings)
    assert "broken.md" in joined and "junk.ics" in joined and "a@household.ics" in joined
    st = state(vault)
    assert "a@household" in st and st["b@household"] == note_b_before
    assert "c@household" in st
    assert note_of(vault, "a@household").status == "confirmed"


def _five(vault):
    for k in range(5):
        add_note(vault, uid=f"e{k}@household", title=f"Event {k}")
    sync(vault)


def test_missing_ics_folder_refuses(vault):
    import shutil
    from household.calsync import CalSyncError
    _five(vault)
    shutil.rmtree(vault / "Events" / ".ics")
    before = (vault / "Events" / ".sync-state.json").read_bytes()
    with pytest.raises(CalSyncError):
        sync(vault)
    assert all(e.status == "confirmed" for e in load_events(vault))
    assert (vault / "Events" / ".sync-state.json").read_bytes() == before


def _wipe(vault, n):
    for k in range(n):
        ics_path(vault, f"e{k}@household").unlink()


def test_mass_vanish_refuses_without_force(vault):
    from household.calsync import CalSyncError
    _five(vault)
    _wipe(vault, 4)
    before = (vault / "Events" / ".sync-state.json").read_bytes()
    with pytest.raises(CalSyncError):
        sync(vault)
    assert all(e.status == "confirmed" for e in load_events(vault))
    assert (vault / "Events" / ".sync-state.json").read_bytes() == before
    assert not ics_path(vault, "e0@household").exists()


def test_mass_vanish_with_force_cancels(vault):
    from household.calsync import reconcile
    _five(vault)
    _wipe(vault, 4)
    r = reconcile(vault, TZ, force=True)
    assert len(r.cancelled) == 4


def test_small_vanish_still_cancels(vault):
    _five(vault)
    _wipe(vault, 1)
    assert sync(vault).cancelled == ["Event 0"]


def test_uidless_ics_never_creates_notes(vault):
    add_note(vault)
    sync(vault)
    p = add_ics(vault, uid="tmp@household", title="No uid")
    p.write_bytes(p.read_bytes().replace(b"UID:tmp@household", b"UID:"))
    for _ in range(3):
        r = sync(vault)
        assert sum("uid" in w.lower() for w in r.warnings) == 1
    assert [e.uid for e in load_events(vault)] == ["u1@household"]


def test_uid_safe_collision_keeps_both(vault):
    add_note(vault, uid="a/b@household", title="Slash")
    add_note(vault, uid="a:b@household", title="Colon")
    sync(vault)
    sync(vault)
    ics = sorted((vault / "Events" / ".ics").glob("*.ics"))
    assert len(ics) == 2
    titles = sorted(b"Slash" in f.read_bytes() and "Slash" or "Colon" for f in ics)
    assert titles == ["Colon", "Slash"]
    assert len(state(vault)) == 2


def test_phone_alarm_plus_note_edit_no_conflict(vault):
    p = add_note(vault)
    sync(vault)
    ip = ics_path(vault)
    ip.write_bytes(ip.read_bytes().replace(
        b"END:VEVENT", b"BEGIN:VALARM\r\nACTION:DISPLAY\r\nDESCRIPTION:x\r\n"
        b"TRIGGER:-PT10M\r\nEND:VALARM\r\nEND:VEVENT"))
    edit_note(p, title="Renamed")
    r = sync(vault)
    assert not r.conflicts
    data = ip.read_bytes()
    assert b"BEGIN:VALARM" in data and b"SUMMARY:Renamed" in data


def test_partial_run_rrule_order_adopts(vault):
    add_note(vault, rrule="FREQ=WEEKLY;BYDAY=TH;INTERVAL=2")
    sync(vault)
    (vault / "Events" / ".sync-state.json").unlink()
    r = sync(vault)
    assert not r.conflicts


def test_partial_run_untitled_adopts(vault):
    p = add_ics(vault, title="")
    sync(vault)
    assert note_of(vault).title == "(untitled)"
    (vault / "Events" / ".sync-state.json").unlink()
    r = sync(vault)
    assert not r.conflicts


def test_cancelled_note_phone_delete_is_final(vault):
    p = add_note(vault)
    sync(vault)
    edit_note(p, status="cancelled")
    sync(vault)
    ics_path(vault).unlink()
    for _ in range(2):
        r = sync(vault)
        assert not r.ics_written and not r.cancelled
        assert not ics_path(vault).exists()
    assert state(vault)["u1@household"]["ics_hash"] is None


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores file permissions")
def test_unreadable_note_does_not_abort(vault):
    p = add_note(vault)
    sync(vault)
    add_note(vault, uid="b@household", title="Beta")
    before = state(vault)["u1@household"]
    p.chmod(0)
    try:
        r = sync(vault)
    finally:
        p.chmod(0o644)
    assert r.ics_written == ["Beta"]
    assert any(p.name in w for w in r.warnings)
    assert state(vault)["u1@household"] == before


def test_malformed_state_entry_raises(vault):
    from household.calsync import CalSyncError
    add_note(vault)
    (vault / "Events" / ".sync-state.json").write_text('{"u1@household": {"note": "x"}}')
    with pytest.raises(CalSyncError, match="u1@household"):
        sync(vault)


def test_unreadable_fallback_ics_is_skipped_not_cancelled(vault):
    add_note(vault, uid="a/b@household", title="Slash")
    add_note(vault, uid="a:b@household", title="Colon")
    sync(vault)
    fallback = [f for f in (vault / "Events" / ".ics").glob("*.ics") if "-" in f.stem.split("@")[-1]]
    assert len(fallback) == 1
    fallback[0].write_bytes(b"\x00 corrupt")
    r = sync(vault)
    assert r.cancelled == [] and any(fallback[0].name in w for w in r.warnings)
    assert fallback[0].read_bytes() == b"\x00 corrupt"
    assert all(e.status == "confirmed" for e in load_events(vault))


def test_purged_cancelled_events_do_not_trip_guard(vault):
    for k in range(6):
        add_note(vault, uid=f"c{k}@household", title=f"Gone {k}", status="cancelled")
    add_note(vault, uid="keep@household", title="Keep")
    sync(vault)
    for k in range(6):
        ics_path(vault, f"c{k}@household").unlink()
    r = sync(vault)
    assert r.cancelled == []


def test_phone_until_utc_rrule_loads_and_syncs(vault):
    rule = "FREQ=WEEKLY;UNTIL=20261201T075959Z"
    add_note(vault, rrule=rule, start=datetime(2026, 11, 12, 19, 0), end=None)
    assert [e.rrule for e in load_events(vault)] == [rule]
    sync(vault)
    ics = ics_path(vault).read_bytes()
    assert b"UNTIL=20261201T075959Z" in ics
    r = sync(vault)  # second pass: the rule round-trips untouched, nothing to do
    assert load_events(vault)[0].rrule == rule
    assert not getattr(r, "errors", [])


# ---- R-3 (ruling R2-19): LAST-MODIFIED tie-break for SEQUENCE-preserving stale copies ----

def _set_lm(path, stamp):
    """Set (or with stamp=None remove) every LAST-MODIFIED line, as a phone or a hand edit
    might; SEQUENCE is left alone."""
    text = path.read_text()
    if stamp is None:
        text = re.sub(r"^LAST-MODIFIED:[^\r\n]*\r?\n", "", text, flags=re.M)
    else:
        text = re.sub(r"^LAST-MODIFIED:[^\r\n]*", f"LAST-MODIFIED:{stamp}", text, flags=re.M)
    path.write_text(text)


def _scenario_g(vault):
    """Sync; keep the copy ('git commit'); a phone retitles without raising SEQUENCE but
    with a newer LAST-MODIFIED; sync adopts it. Returns the committed bytes."""
    add_note(vault)
    sync(vault)
    p = ics_path(vault)
    committed = p.read_bytes()
    seq = state(vault)["u1@household"]["synced_seq"]
    p.write_bytes(committed.replace(b"SUMMARY:Block party", b"SUMMARY:Phone title"))
    _set_lm(p, "20991231T000000Z")
    r = sync(vault)
    assert r.notes_updated == ["Phone title"] and not r.conflicts   # equal SEQUENCE, newer LM
    assert state(vault)["u1@household"]["synced_seq"] == seq
    assert state(vault)["u1@household"]["synced_lm"] == "2099-12-31T00:00:00+00:00"
    return committed


def test_scenario_g_sequence_preserving_stale_copy_conflicts(vault):
    from household.calsync import seq_of
    committed = _scenario_g(vault)
    p = ics_path(vault)
    assert seq_of(committed) == seq_of(p.read_bytes())         # the guard's SEQUENCE ties
    p.write_bytes(committed)                                   # 'git checkout' the old copy
    r = sync(vault)
    assert r.conflicts == ["Phone title"] and not r.notes_updated
    assert any("older copy than the last sync" in w for w in r.warnings)
    n = note_of(vault)
    assert n.title == "Phone title" and n.sync_conflict


def test_equal_sequence_newer_last_modified_is_adopted(vault):
    _scenario_g(vault)                  # the adoption step asserts inside
    p = ics_path(vault)
    p.write_bytes(p.read_bytes().replace(b"SUMMARY:Phone title", b"SUMMARY:Phone again"))
    _set_lm(p, "21000101T000000Z")
    r = sync(vault)
    assert r.notes_updated == ["Phone again"] and not r.conflicts


def test_missing_last_modified_falls_back_to_sequence_only(vault):
    committed = _scenario_g(vault)
    p = ics_path(vault)
    p.write_bytes(committed)
    _set_lm(p, None)                    # the old copy carries no LAST-MODIFIED
    r = sync(vault)
    assert not r.conflicts and r.notes_updated == ["Block party"]   # unchanged R2-18 behaviour


def test_legacy_state_entry_without_synced_lm_is_sequence_only(vault):
    committed = _scenario_g(vault)
    s = state(vault)
    del s["u1@household"]["synced_lm"]
    (vault / "Events" / ".sync-state.json").write_text(json.dumps(s))
    ics_path(vault).write_bytes(committed)
    r = sync(vault)
    assert not r.conflicts and r.notes_updated == ["Block party"]
    assert state(vault)["u1@household"]["synced_lm"]            # recorded from now on
