import re
from datetime import date
from decimal import Decimal

from household.__main__ import main
from household.bulletin import render_bulletin
from household.journal import Posting, Transaction, append_transactions
from household.reconcile import reconcile
from tests.conftest import requires_hledger

SHARED = "assets:shared-checking"
TODAY = date(2026, 11, 12)


def _bill(vault, stem, title, goal, amount="50.00", recurrence="monthly", paid_from="shared"):
    (vault / "Bills" / f"{stem}.md").write_text(
        f"---\ntitle: {title}\npayee: Acme\namount: {amount}\ncategory: utilities\n"
        f"recurrence: {recurrence}\ndue_day: {goal.day}\ngoal_date: {goal.isoformat()}\n"
        f"paid_from: {paid_from}\nstatus: queued\n---\nbody\n")


def _seed(vault):
    j = vault / "Ledger" / "house.journal"
    append_transactions(j, [
        Transaction(date(2026, 10, 1), "Opening balance",
                    [Posting(SHARED, Decimal("1000.00")), Posting("equity:opening")]),
        Transaction(date(2026, 10, 5), "Electric",
                    [Posting("expenses:house:utilities", Decimal("80.00")), Posting(SHARED)],
                    comment="bill:power"),
        Transaction(date(2026, 10, 6), "Water",
                    [Posting("expenses:house:utilities", Decimal("1234.50")),
                     Posting("equity:members:bob")], comment="bill:water"),
    ])
    return j


@requires_hledger
def test_bulletin_lists_due_window(vault):
    _seed(vault)
    _bill(vault, "a", "Alpha", TODAY)
    _bill(vault, "b", "Beta", date(2026, 11, 26))
    _bill(vault, "c", "Gamma", date(2026, 11, 27))
    out = render_bulletin(vault, TODAY)
    assert out.splitlines()[0] == "House bulletin — Thursday, November 12"
    assert "Nov 12 · Alpha · $50.00" in out
    assert "Nov 26 · Beta · $50.00" in out
    assert "Gamma" not in out
    assert out.index("Alpha") < out.index("Beta")
    assert "Bills in the next 14 days:" in out


@requires_hledger
def test_bulletin_no_bills_due(vault):
    _seed(vault)
    assert "No bills due." in render_bulletin(vault, TODAY)


@requires_hledger
def test_bulletin_shows_mismatch_flag(vault):
    _seed(vault)
    reconcile(vault, Decimal("900"), date(2026, 11, 1))
    out = render_bulletin(vault, TODAY)
    assert "⚠️ Bank and ledger disagree by $20.00 since 2026-11-01" in out
    assert "last reconciled" not in out


@requires_hledger
def test_bulletin_unreconciled_label(vault):
    _seed(vault)
    out = render_bulletin(vault, TODAY)
    assert "Shared account: $920.00 (not yet reconciled)" in out
    assert "⚠️" not in out


@requires_hledger
def test_bulletin_reconciled_label(vault):
    _seed(vault)
    reconcile(vault, Decimal("920"), date(2026, 11, 1))
    assert "(last reconciled 2026-11-01)" in render_bulletin(vault, TODAY)


@requires_hledger
def test_covered_lines(vault):
    _seed(vault)
    out = render_bulletin(vault, TODAY)
    assert "Electric · $80.00 · paid by shared account" in out
    assert "Water · $1,234.50 · paid by bob" in out


@requires_hledger
def test_preview_does_not_record(vault, capsys):
    _seed(vault)
    args = ["bulletin", "--vault", str(vault), "--date", "2026-11-12"]
    assert main(args) == 0
    first = capsys.readouterr().out
    assert main(args) == 0
    assert capsys.readouterr().out == first
    assert "Electric" in first
    assert not (vault / "Ledger" / "bulletins.log").exists()
    assert main(args + ["--posted"]) == 0
    capsys.readouterr()
    assert (vault / "Ledger" / "bulletins.log").read_text() == "2026-11-12 3\n"
    assert main(args) == 0
    after = capsys.readouterr().out
    assert "Electric" not in after and "Water" not in after
    assert "Covered since last bulletin:" in after


@requires_hledger
def test_covered_only_after_last_posted(vault):
    _seed(vault)
    (vault / "Ledger" / "bulletins.log").write_text("2026-10-05\n\n")
    out = render_bulletin(vault, TODAY)
    assert "Water" in out and "Electric" not in out


@requires_hledger
def test_bulletin_never_reports_shortfall(vault):
    j = _seed(vault)
    append_transactions(j, [Transaction(date(2026, 10, 7), "Contribution from alice",
                                        [Posting(SHARED, Decimal("200.00")),
                                         Posting("equity:members:alice")])])
    _bill(vault, "a", "Alpha", TODAY)
    out = render_bulletin(vault, TODAY)
    # Substring check: fixture titles must not contain these ("Power" contains "owe").
    low = out.lower()
    for word in ("owe", "behind", "short", "hasn't", "has not", "didn't", "missing"):
        assert word not in low, word
    for name in ("alice", "bob", "carol"):
        for m in re.finditer(name, low):
            assert low[:m.start()].endswith("paid by "), (name, out)


@requires_hledger
def test_future_payment_not_covered_yet(vault):
    j = _seed(vault)
    append_transactions(j, [Transaction(date(2026, 11, 20), "Roof",
                                        [Posting("expenses:house:maintenance", Decimal("9.00")),
                                         Posting(SHARED)])])
    assert "Roof" not in render_bulletin(vault, TODAY)
    assert "Roof · $9.00" in render_bulletin(vault, date(2026, 11, 21))


@requires_hledger
def test_split_payment_sums_and_attributes(vault):
    j = _seed(vault)
    append_transactions(j, [
        Transaction(date(2026, 11, 1), "Combo",
                    [Posting("expenses:house:utilities", Decimal("10.00")),
                     Posting("expenses:house:rent", Decimal("5.50")),
                     Posting("equity:members:carol")]),
        Transaction(date(2026, 11, 2), "Odd",
                    [Posting("expenses:house:utilities", Decimal("3.00")),
                     Posting("equity:opening")])])
    out = render_bulletin(vault, TODAY)
    assert "Combo · $15.50 · paid by carol" in out
    assert "Odd · $3.00\n" in out


@requires_hledger
def test_unparseable_mismatch_still_flagged(vault):
    _seed(vault)
    (vault / "Ledger" / "mismatches.md").write_text("# m\n\n- [ ] garbled line\n")
    assert "⚠️ Bank and ledger disagree (see Ledger/mismatches.md)" in render_bulletin(vault, TODAY)


@requires_hledger
def test_past_due_bill_listed(vault):
    _seed(vault)
    _bill(vault, "a", "Alpha", date(2026, 11, 1))
    _bill(vault, "b", "Beta", TODAY)
    out = render_bulletin(vault, TODAY)
    assert "Nov 1 · Alpha · $50.00" in out
    assert out.index("Alpha") < out.index("Beta")
    assert "overdue" not in out.lower() and "late" not in out.lower()


@requires_hledger
def test_malformed_log_is_clear_error(vault, capsys):
    _seed(vault)
    (vault / "Ledger" / "bulletins.log").write_text("2026-10-05\nnot-a-date\n")
    assert main(["bulletin", "--vault", str(vault), "--date", "2026-11-12"]) == 1
    assert "bulletins.log" in capsys.readouterr().err


@requires_hledger
def test_posted_earlier_date_refused(vault, capsys):
    _seed(vault)
    log = vault / "Ledger" / "bulletins.log"
    log.write_text("2026-11-12\n")
    assert main(["bulletin", "--vault", str(vault), "--date", "2026-11-01", "--posted"]) == 1
    assert "refusing" in capsys.readouterr().err
    assert log.read_text() == "2026-11-12\n"


@requires_hledger
def test_late_recorded_payment_covered_next_time(vault, capsys):
    j = _seed(vault)
    args = ["bulletin", "--vault", str(vault), "--date", "2026-11-12"]
    assert main(args + ["--posted"]) == 0
    capsys.readouterr()
    # Recorded after the post, but dated before it.
    append_transactions(j, [Transaction(date(2026, 11, 3), "Late gas",
                                        [Posting("expenses:house:utilities", Decimal("7.00")),
                                         Posting(SHARED)])])
    out = render_bulletin(vault, date(2026, 11, 13))
    assert "Late gas · $7.00 · paid by shared account" in out
    assert "Electric" not in out and "Water" not in out


@requires_hledger
def test_future_dated_txn_covered_once_its_date_arrives(vault, capsys):
    j = _seed(vault)
    append_transactions(j, [Transaction(date(2026, 11, 20), "Roof",
                                        [Posting("expenses:house:maintenance", Decimal("9.00")),
                                         Posting(SHARED)])])
    assert main(["bulletin", "--vault", str(vault), "--date", "2026-11-12", "--posted"]) == 0
    assert "Roof" not in capsys.readouterr().out
    out = render_bulletin(vault, date(2026, 11, 21))
    assert "Roof · $9.00" in out and "Electric" not in out


@requires_hledger
def test_log_line_records_date_and_txnidx(vault):
    _seed(vault)
    assert main(["bulletin", "--vault", str(vault), "--date", "2026-11-12", "--posted"]) == 0
    assert (vault / "Ledger" / "bulletins.log").read_text() == "2026-11-12 3\n"


@requires_hledger
def test_old_date_only_log_line_still_parses(vault):
    j = _seed(vault)
    (vault / "Ledger" / "bulletins.log").write_text("2026-10-05\n")
    append_transactions(j, [Transaction(date(2026, 10, 4), "Old late",
                                        [Posting("expenses:house:utilities", Decimal("1.00")),
                                         Posting(SHARED)])])
    out = render_bulletin(vault, TODAY)
    # Date-only line: idx unknown, so the old date filter applies.
    assert "Water" in out and "Electric" not in out and "Old late" not in out


# ---- events section (Plan 2, Task 5) ----
from datetime import datetime  # noqa: E402

from household.events import Event, write_event  # noqa: E402


def _tz(vault):
    p = vault / "household.yaml"
    p.write_text(p.read_text() + "timezone: America/Los_Angeles\n")


def _event(vault, title="Block party", start=datetime(2026, 11, 20, 19, 0), **kw):
    base = dict(path=None, uid=f"{title}@household", title=title, start=start, end=None,
                all_day=not isinstance(start, datetime), location="", description="",
                rrule="", status="confirmed", sync_conflict=False)
    base.update(kw)
    return write_event(vault, Event(**base))


@requires_hledger
def test_bulletin_lists_events_in_window(vault):
    _seed(vault)
    _tz(vault)
    _event(vault, "Block party", location="Front yard")
    _event(vault, "Trash day", start=date(2026, 11, 13))
    _event(vault, "Far away", start=date(2026, 12, 30))
    _event(vault, "Past", start=date(2026, 11, 11))
    out = render_bulletin(vault, TODAY)
    assert "Events in the next 14 days:" in out
    assert "Nov 20 7:00 pm · Block party · Front yard" in out
    assert "Nov 13 · Trash day" in out
    assert "Far away" not in out and "Past" not in out
    assert out.index("Trash day") < out.index("Block party")
    assert out.index("Events in the next") > out.index("Bills in the next")


@requires_hledger
def test_bulletin_no_events(vault):
    _seed(vault)
    _tz(vault)
    assert "Events in the next 14 days:\nNo events." in render_bulletin(vault, TODAY)


@requires_hledger
def test_bulletin_excludes_cancelled(vault):
    _seed(vault)
    _tz(vault)
    _event(vault, "Called off", status="cancelled")
    assert "Called off" not in render_bulletin(vault, TODAY)


@requires_hledger
def test_bulletin_expands_weekly_rrule(vault):
    _seed(vault)
    _tz(vault)
    _event(vault, "Standup", start=datetime(2026, 11, 12, 9, 0), rrule="FREQ=WEEKLY")
    out = render_bulletin(vault, TODAY)
    assert out.count("· Standup") == 3  # Nov 12, 19, 26 all fall in [today, today+14]
    assert "Nov 19 9:00 am · Standup" in out


@requires_hledger
def test_bulletin_flags_conflict(vault):
    _seed(vault)
    _tz(vault)
    _event(vault, "Block party", sync_conflict=True)
    assert "⚠️ Calendar conflict on Block party (seat to resolve)" in render_bulletin(vault, TODAY)


@requires_hledger
def test_bulletin_running_multiday_listed_once(vault):
    _seed(vault)
    _tz(vault)
    _event(vault, "Retreat", start=date(2026, 11, 10), end=date(2026, 11, 14))
    out = render_bulletin(vault, TODAY)
    assert out.count("Retreat") == 1
    assert "Nov 10 · Retreat · through Nov 13" in out


@requires_hledger
def test_bulletin_unreadable_event_does_not_break(vault):
    _seed(vault)
    _tz(vault)
    _event(vault, "Fine", start=date(2026, 11, 13))
    (vault / "Events" / "broken.md").write_text("no frontmatter here")
    out = render_bulletin(vault, TODAY)
    assert "Nov 13 · Fine" in out
    assert "⚠️ Unreadable event note: broken.md" in out


@requires_hledger
def test_bulletin_bad_rrule_lists_base_and_warns(vault, monkeypatch):
    # load-time validation already rejects most bad rules; this covers a rule that parses
    # at load but fails when expanded
    _seed(vault)
    _tz(vault)
    _event(vault, "Odd", start=date(2026, 11, 13), rrule="FREQ=WEEKLY")

    def boom(*a, **k):
        raise ValueError("nope")
    monkeypatch.setattr("household.bulletin.parse_rrule", boom)
    out = render_bulletin(vault, TODAY)
    assert "Nov 13 · Odd" in out
    assert "⚠️ Could not read the repeat rule on Odd" in out


@requires_hledger
def test_bulletin_without_timezone_unchanged(vault):
    _seed(vault)
    _event(vault, "Block party")
    out = render_bulletin(vault, TODAY)
    assert "Events in the next" not in out and "Block party" not in out


@requires_hledger
def test_bulletin_expands_until_utc_rule(vault):
    _seed(vault)
    _tz(vault)
    # 07:59:59Z Nov 20 is 23:59:59 PST Nov 19, so the Nov 19 7 pm occurrence is the last
    _event(vault, "Weekly", start=datetime(2026, 11, 12, 19, 0),
           rrule="FREQ=WEEKLY;UNTIL=20261120T075959Z")
    out = render_bulletin(vault, TODAY)
    assert out.count("· Weekly") == 2
    assert "⚠️" not in out


@requires_hledger
def test_bulletin_caps_pathological_rrule_with_flag(vault):
    _seed(vault)
    _tz(vault)
    _event(vault, "Spam", start=datetime(2026, 11, 12, 9, 0), rrule="FREQ=SECONDLY")
    out = render_bulletin(vault, TODAY)
    assert out.count("· Spam") == 16
    assert "⚠️ Showing the first 16 of Spam" in out


@requires_hledger
def test_bulletin_daily_rule_fits_cap_without_flag(vault):
    _seed(vault)
    _tz(vault)
    _event(vault, "Daily", start=date(2026, 11, 12), rrule="FREQ=DAILY")
    out = render_bulletin(vault, TODAY)
    assert out.count("· Daily") == 15 and "Showing the first" not in out


@requires_hledger
def test_bulletin_weekly_stays_7pm_across_dst(vault):
    _seed(vault)
    _tz(vault)
    # DST ended Nov 1 2026; wall-clock time must not shift
    _event(vault, "Dinner", start=datetime(2026, 10, 25, 19, 0), rrule="FREQ=WEEKLY")
    out = render_bulletin(vault, TODAY)
    assert "Nov 15 7:00 pm · Dinner" in out and "Nov 22 7:00 pm · Dinner" in out


@requires_hledger
def test_bulletin_window_includes_today_plus_days(vault):
    _seed(vault)
    _tz(vault)
    _event(vault, "Edge", start=datetime(2026, 11, 26, 23, 30))
    _event(vault, "Beyond", start=datetime(2026, 11, 27, 0, 0))
    out = render_bulletin(vault, TODAY)
    assert "Edge" in out and "Beyond" not in out


# ---- last calendar-sync refusal (Plan 2, Task 6) ----
import json  # noqa: E402


def _log(vault, *records):
    (vault / "Logs").mkdir(exist_ok=True)
    with open(vault / "Logs" / "household.log", "a", encoding="utf-8") as f:
        for command, status, message, ts in records:
            f.write(json.dumps({"ts": ts, "command": command, "status": status,
                                "message": message, "outcome": {}}) + "\n")


@requires_hledger
def test_bulletin_shows_last_refused_calendar_sync(vault):
    _seed(vault)
    _tz(vault)
    _log(vault, ("calendar sync", "refused", "5 of 8 known events vanished\nsecond line",
                 "2026-11-12T09:15:02-08:00"))
    out = render_bulletin(vault, TODAY)
    assert "⚠️ Last calendar sync was refused at 2026-11-12 09:15: 5 of 8 known events vanished" in out
    assert "second line" not in out


@requires_hledger
def test_bulletin_clears_refusal_after_good_sync(vault):
    _seed(vault)
    _tz(vault)
    _log(vault, ("calendar sync", "refused", "boom", "2026-11-12T09:15:02-08:00"),
         ("calendar sync", "ok", "", "2026-11-12T09:30:02-08:00"))
    assert "Last calendar sync" not in render_bulletin(vault, TODAY)


@requires_hledger
def test_bulletin_refusal_line_survives_a_damaged_log(vault):
    _seed(vault)
    _tz(vault)
    _log(vault, ("calendar sync", "error", "network down", "2026-11-12T09:15:02-08:00"))
    with open(vault / "Logs" / "household.log", "a") as f:
        f.write("not json\n")
    assert "⚠️ Last calendar sync failed at 2026-11-12 09:15: network down" in render_bulletin(vault, TODAY)


def _rec(vault, **rec):
    (vault / "Logs").mkdir(exist_ok=True)
    rec.setdefault("command", "calendar sync")
    rec.setdefault("outcome", {})
    rec.setdefault("message", "")
    with open(vault / "Logs" / "household.log", "a", encoding="utf-8") as f:
        f.write(json.dumps(rec) + "\n")


NOW = datetime.fromisoformat("2026-11-12T10:00:00-08:00")


@requires_hledger
def test_no_network_success_keeps_network_failure_flag(vault):
    """T6a: a --no-network run never reached the calendar, so it cannot clear the warning."""
    _seed(vault)
    _tz(vault)
    _rec(vault, status="error", message="network down", ts="2026-11-12T09:15:02-08:00",
         args={"no_network": False})
    _rec(vault, status="ok", ts="2026-11-12T09:20:02-08:00", args={"no_network": True})
    assert "⚠️ Last calendar sync failed at 2026-11-12 09:15: network down" in \
        render_bulletin(vault, TODAY, now=NOW)


@requires_hledger
def test_sync_problem_shows_phase_exit_code_and_error_line(vault):
    """The first line of a vdirsyncer failure is 'Syncing household', which says nothing;
    show the step, the exit code and the last informative error line instead."""
    _seed(vault)
    _tz(vault)
    msg = ("vdirsyncer sync failed: Syncing household\nCopying (updating) item x to remote\n"
           "error: Unknown error occurred for household: 401 Unauthorized\n"
           "error: Use `-vdebug` to see the full traceback.\nerror: 1 out of 1 tasks failed.")
    _rec(vault, status="error", message=msg, ts="2026-11-12T09:15:02-08:00",
         args={"no_network": False}, outcome={"phase": "push", "vdirsyncer_exit_code": 1})
    out = render_bulletin(vault, TODAY, now=NOW)
    assert ("⚠️ Last calendar sync failed at 2026-11-12 09:15 (push, vdirsyncer exit 1): "
            "error: Unknown error occurred for household: 401 Unauthorized") in out


def _calendar_configured(vault):
    p = vault / "household.yaml"
    p.write_text(p.read_text() + "timezone: America/Los_Angeles\n"
                 "vdirsyncer_config: vdirsyncer.conf\n")


@requires_hledger
def test_stale_calendar_sync_is_flagged(vault):
    """A stopped timer is silent; the bulletin is where someone will notice."""
    _seed(vault)
    _calendar_configured(vault)
    _rec(vault, status="ok", ts="2026-11-12T07:30:00-08:00", args={"no_network": False})
    _rec(vault, status="ok", ts="2026-11-12T09:50:00-08:00", args={"no_network": True})
    out = render_bulletin(vault, TODAY, now=NOW)
    assert "⚠️ Calendar last synced 2026-11-12 07:30 (timer may be stopped)" in out


@requires_hledger
def test_recent_calendar_sync_not_flagged_stale(vault):
    _seed(vault)
    _calendar_configured(vault)
    _rec(vault, status="ok", ts="2026-11-12T08:30:00-08:00", args={"no_network": False})
    assert "Calendar last synced" not in render_bulletin(vault, TODAY, now=NOW)


@requires_hledger
def test_never_synced_calendar_is_flagged(vault):
    _seed(vault)
    _calendar_configured(vault)
    out = render_bulletin(vault, TODAY, now=NOW)
    assert "⚠️ Calendar has never synced (timer may be stopped)" in out


@requires_hledger
def test_no_stale_flag_without_calendar_config(vault):
    _seed(vault)
    _tz(vault)
    assert "synced" not in render_bulletin(vault, TODAY, now=NOW)
