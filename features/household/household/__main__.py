"""CLI: python -m household <command> --vault <path>. Later tasks add more subcommands."""
import argparse
import re
import shutil
import sys
from datetime import date, datetime
from pathlib import Path

from household.bills import BillError, already_paid, find_bill, load_bills, mark_paid
from household.bulletin import BulletinError, record_posted, render_bulletin
from household.config import Config, ConfigError, load_config
from household.errors import CalSyncError, EventError, MassVanishError
from household.forecast import expense_forecast
from household.journal import (JournalError, Posting, Transaction, append_transactions,
                               format_amount, has_transactions)
from household.money import MoneyError, parse_amount, parse_balance, validate_text
from household.reconcile import reconcile
from household.runlog import RunLog, finish, note, tail
from household.vdir import VdirError, run_vdirsyncer

# The event and calendar commands import household.events / household.calsync inside their
# handlers: those need python3-icalendar and dateutil, and the money commands must not (I3).

TEMPLATE = Path(__file__).resolve().parent.parent / "template"

CALENDAR_LIBS = (("icalendar", "python3-icalendar"), ("dateutil", "python3-dateutil"))


def import_calsync():
    """household.calsync, or a one-line refusal naming the missing packages (M4)."""
    try:
        from household import calsync
    except ImportError as e:
        import importlib
        missing = []
        for module, package in CALENDAR_LIBS:
            try:
                importlib.import_module(module)
            except ImportError:
                missing.append(package)
        if not missing:
            raise
        raise CalSyncError(f"calendar sync needs {' and '.join(missing)}, which "
                           f"{'is' if len(missing) == 1 else 'are'} not installed "
                           f"(apt install {' '.join(missing)})") from e
    return calsync


def cmd_init(args) -> int:
    target = Path(args.vault)
    if target.exists() and (not target.is_dir() or any(target.iterdir())):
        print(f"error: {target} exists and is not an empty directory", file=sys.stderr)
        return 1
    shutil.copytree(TEMPLATE, target, dirs_exist_ok=True)
    note(args, target=str(target))
    args.log_vault = target            # no vault log existed before: log into the new one
    print(f"created household vault at {target}")
    return 0


def journal_path(vault) -> Path:
    return Path(vault) / "Ledger" / "house.journal"


def parse_date(text: str) -> date:
    try:
        return date.fromisoformat(text)
    except ValueError as e:
        raise MoneyError(f"not a valid date (use YYYY-MM-DD): {text!r}") from e


def cmd_open(args) -> int:
    cfg = load_config(args.vault)
    j = journal_path(args.vault)
    if has_transactions(j):
        raise JournalError("journal already has transactions; open can only run once")
    amount = parse_balance(args.balance)
    append_transactions(j, [Transaction(parse_date(args.date), "Opening balance", [
        Posting(cfg.shared_account, amount), Posting("equity:opening")])])
    note(args, amount=str(amount), date=args.date)
    print(f"opened with balance {amount}")
    return 0


def cmd_contribute(args) -> int:
    cfg: Config = load_config(args.vault)
    if args.member not in cfg.members:
        raise ConfigError(f"unknown member {args.member!r}; members: {', '.join(cfg.members)}")
    amount = parse_amount(args.amount)
    when = parse_date(args.date) if args.date else date.today()
    append_transactions(journal_path(args.vault), [Transaction(when, f"Contribution from {args.member}", [
        Posting(cfg.shared_account, amount), Posting(f"equity:members:{args.member}")])])
    note(args, amount=str(amount), member=args.member, date=str(when))
    print(f"recorded {amount} from {args.member}")
    return 0


def cmd_pay(args) -> int:
    cfg: Config = load_config(args.vault)
    bill = find_bill(load_bills(args.vault), args.bill)
    note(args, bill_title=bill.title, bill_stem=bill.path.stem, again=bool(args.again))
    if bill.status == "cancelled":
        raise BillError(f"{bill.path.name} is cancelled")
    when = parse_date(args.date) if args.date else date.today()
    if not args.again and already_paid(bill, when):
        raise BillError(f"{bill.title} is already paid for this cycle "
                        f"(last_paid {bill.last_paid}); use --again to record another payment")
    payer = args.payer or bill.paid_from
    if payer == "shared":
        source = cfg.shared_account
    elif payer in cfg.members:
        source = f"equity:members:{payer}"
    else:
        raise ConfigError(f"unknown payer {payer!r}; use shared or one of: {', '.join(cfg.members)}")
    amount = parse_amount(args.amount) if args.amount else bill.amount
    note(args, amount=str(amount), payer=payer)
    description = validate_text(bill.title, "title")
    append_transactions(journal_path(args.vault), [Transaction(
        when, description,
        [Posting(f"expenses:house:{bill.category}", amount), Posting(source)],
        comment=f"bill:{bill.path.stem}")])
    try:
        mark_paid(bill, when, advance=not args.again)
    except (OSError, ValueError) as e:
        note(args, journal_written=True, bill_updated=False)
        print(f"error: payment WAS recorded in {journal_path(args.vault)} but updating "
              f"{bill.path} failed ({e}); edit last_paid/goal_date/status in the note by hand",
              file=sys.stderr)
        return 1
    try:
        note(args, new_goal_date=str(find_bill(load_bills(args.vault), args.bill).goal_date))
    except BillError:
        pass                           # the payment is done; a log detail must not fail it
    print(f"paid {bill.title}: {amount} from {payer}")
    return 0


def count_resolved(vault: Path) -> int:
    """Resolved ('- [x]') lines in Ledger/mismatches.md, to log how many a reconcile closed."""
    try:
        text = (vault / "Ledger" / "mismatches.md").read_text(encoding="utf-8")
    except OSError:
        return 0
    return sum(1 for ln in text.splitlines() if ln.startswith("- [x]"))


def cmd_reconcile(args) -> int:
    stated = parse_balance(args.balance)
    on = parse_date(args.date) if args.date else date.today()
    before = count_resolved(Path(args.vault))
    r = reconcile(Path(args.vault), stated, on)
    note(args, stated=str(r.stated), ledger=str(r.computed), matched=r.matched,
         resolved=count_resolved(Path(args.vault)) - before)
    if r.matched:
        print(f"matched: ledger and bank agree at {r.computed} on {on}")
    else:
        print(f"not matched: bank {r.stated}, ledger {r.computed}; flagged in Ledger/mismatches.md")
    return 0


def bulletin_counts(text: str) -> dict:
    """Line counts per bulletin section; the text itself is never logged."""
    section, counts = "header", {"flags": 0, "bills": 0, "covered": 0,
                                   "events": 0, "conflicts": 0}
    for ln in text.splitlines():
        if ln.startswith("Bills in the next"):
            section = "bills"
        elif ln.startswith("Events in the next"):
            section = "events"
        elif ln.startswith("Covered since"):
            section = "covered"
        elif ln.startswith("⚠️"):
            counts["flags"] += 1
            counts["conflicts"] += ln.startswith("⚠️ Calendar conflict")
        elif ln.strip() and section in ("bills", "covered", "events") and ln not in (
                "No bills due.", "Nothing new.", "No events."):
            counts[section] += 1
    return counts


def cmd_bulletin(args) -> int:
    on = parse_date(args.date) if args.date else date.today()
    text = render_bulletin(Path(args.vault), on, args.days)
    if args.posted:
        record_posted(Path(args.vault), on)
    note(args, posted=bool(args.posted), counts=bulletin_counts(text))
    print(text, end="")
    return 0


def cmd_forecast(args) -> int:
    on = parse_date(args.date) if args.date else date.today()
    if args.months < 1:
        raise MoneyError("--months must be at least 1")
    rows = expense_forecast(Path(args.vault), on, args.months)
    note(args, months=args.months, total=str(rows[-1][1]))
    for label, amount in rows:
        print(f"{label}: {format_amount(amount)}")
    return 0


def cmd_event_add(args) -> int:
    from household.events import (Event, check_rrule, check_span, new_uid, parse_when,
                                  validate_event_text, write_event)
    title = validate_event_text(args.title, "title")
    start = parse_when(args.start, "--start", "event")
    end = parse_when(args.end, "--end", "event") if args.end else None
    check_span(start, end, "event")
    location = validate_event_text(args.location, "location", required=False)
    description = validate_event_text(args.description, "description", multiline=True,
                                      max_len=4000, required=False)
    rrule = validate_event_text(args.rrule, "rrule", required=False)
    if rrule.upper().startswith("RRULE:"):
        rrule = rrule[6:]
    check_rrule(rrule, start, "--rrule")
    event = Event(path=None, uid=new_uid(), title=title, start=start, end=end,
                  all_day=not isinstance(start, datetime), location=location,
                  description=description, rrule=rrule,
                  status="confirmed", sync_conflict=False)
    path = write_event(Path(args.vault), event)
    note(args, uid=event.uid, title=title)
    print(f"created {path}")
    return 0


def calendar_config(vault) -> tuple[str, Path]:
    """(timezone, absolute vdirsyncer config path); both are required for calendar commands."""
    cfg = load_config(vault)
    if not cfg.timezone:
        raise ConfigError("household.yaml needs timezone (an IANA name such as "
                          "America/Los_Angeles) for calendar commands")
    if not cfg.vdirsyncer_config:
        raise ConfigError("household.yaml needs vdirsyncer_config (path to vdirsyncer.conf; "
                          "see vdirsyncer.conf.example)")
    path = Path(cfg.vdirsyncer_config).expanduser()
    if not path.is_absolute():
        path = Path(vault) / path
    if not path.is_file():
        raise ConfigError(f"vdirsyncer_config {path} does not exist")
    return cfg.timezone, path


EMPTIED_RE = re.compile(r'Storage "([^"]+)" was completely emptied')


def vdir_failure(e: VdirError, config: Path) -> VdirError:
    """Translate vdirsyncer's "completely emptied" refusal. No flag automates either case:
    `--force-delete` would propagate the emptiness to the other side, so we never pass it."""
    text = str(e)
    if "completely emptied" not in text:
        return e
    m = EMPTIED_RE.search(text)
    side = None
    if m:
        name = m.group(1)
        stores = re.findall(r"^\[storage\s+([^\]\s]+)\]", config.read_text(errors="replace"), re.M)
        if name == "local" or (stores and name == stores[0]):
            side = "local"
        elif name == "remote" or (len(stores) > 1 and name == stores[1]):
            side = "remote"
    if side == "local":
        return VdirError(f"{text}\nlocal calendar folder emptied: this is a local problem. Restore "
                         "Events/.ics (e.g. git checkout, from a commit made after the last "
                         "sync) and re-run; never delete Events/.sync-state.json. Never use "
                         "vdirsyncer --force-delete.")
    if side == "remote":
        return VdirError(f"{text}\nthe shared calendar appears empty: confirm in the calendar app "
                         "before doing anything; see SOPs/calendar.md. Never use vdirsyncer "
                         "--force-delete.")
    return VdirError(f"{text}\nvdirsyncer refused because a side was emptied; stopping. Never use "
                     "vdirsyncer --force-delete; see SOPs/calendar.md.")


def vdir_sync(config: Path, *, discover: bool = False, phase: str = "pull") -> None:
    """One handler for every vdirsyncer sync. With discover=True it runs `discover` once if
    vdirsyncer says the pair was never discovered (the only text match left: vdirsyncer
    exposes no exit code for it)."""
    try:
        try:
            run_vdirsyncer(config, "sync")
        except VdirError as e:
            if not (discover and "vdirsyncer discover" in str(e)):
                raise
            phase = "discover"
            run_vdirsyncer(config, "discover")
            phase = "pull"
            run_vdirsyncer(config, "sync")
    except VdirError as e:
        e.phase = phase                # lets the run log say which step failed
        translated = vdir_failure(e, config)
        translated.phase, translated.exit_code, translated.stderr = e.phase, e.exit_code, e.stderr
        raise translated from e


def note_vdir_failure(args, e: VdirError) -> None:
    note(args, phase=e.phase, vdirsyncer_exit_code=e.exit_code,
         vdirsyncer_stderr=tail(e.stderr or ""))


def report_outcome(r) -> dict:
    """The SyncReport for the log: {list: [{title, uid}]} straight from the (title, uid) pairs
    reconcile recorded; warnings are the report's own strings."""
    out = {name: [{"title": t, "uid": u} for t, u in r.pairs.get(name, [])]
           for name in ("notes_created", "notes_updated", "ics_written", "cancelled",
                        "conflicts", "notes_recreated")}
    out["warnings"] = list(r.warnings)
    return out


def print_report(r, pushed: bool = False, push_failed: bool = False) -> None:
    """push_failed: the calendar copies were written locally but never reached the calendar,
    so the report does not claim them (M3); the error line says the push failed."""
    lines = [("created note", r.notes_created), ("updated note", r.notes_updated),
             ("wrote calendar copy", [] if push_failed else r.ics_written),
             ("cancelled", r.cancelled),
             ("recreated note", r.notes_recreated)]
    for label, items in lines:
        if items:
            print(f"{label}: {', '.join(items)}")
    for item in r.conflicts:
        print(f"conflict: {item} changed on both sides; resolve with "
              f"`calendar resolve {item!r} --keep note|calendar`")
    for w in r.warnings:
        print(f"warning: {w}")
    if push_failed:
        return
    if not any(items for _, items in lines) and not r.conflicts and not r.warnings:
        print("calendar synced" if pushed else "calendar already in sync")


def ics_names(vault: Path) -> set[str]:
    folder = vault / "Events" / ".ics"
    return {p.name for p in folder.glob("*.ics") if not p.name.startswith(".")}


def _leading_int(text: str) -> int | None:
    m = re.match(r"\d+", text)
    return int(m.group()) if m else None


def cmd_calendar_sync(args) -> int:
    calsync = import_calsync()
    vault = Path(args.vault)
    tz, config = calendar_config(args.vault)
    network = not args.no_network
    note(args, network=network, force=bool(args.force))
    with calsync.sync_lock(vault):     # the timer and a hand-run sync never interleave (I5)
        return _calendar_sync(args, calsync, vault, tz, config, network)


def _calendar_sync(args, calsync, vault: Path, tz: str, config: Path, network: bool) -> int:
    # A recorded .ics missing locally is a lost file, not a calendar deletion: vdirsyncer
    # would push it, and a reconcile would cancel the note. Checked in every mode, ignoring
    # --force. Only files vdirsyncer itself removed (the marker) are exempt.
    calsync.prune_pulled(vault)
    missing = calsync.check_local_integrity(vault)
    if missing:
        note(args, missing_files=list(missing))
        shown = ", ".join(missing[:5]) + (" ..." if len(missing) > 5 else "")
        conflicted = calsync.conflicted_owners(vault, missing)
        hint = (f" For an event in conflict ({', '.join(conflicted)}), settle it with "
                "`calendar resolve <event> --keep note` instead." if conflicted else "")
        raise CalSyncError(
            f"{len(missing)} calendar file(s) recorded as synced are missing from "
            f"Events/.ics ({shown}); stopping before anything is changed or pushed. "
            "Restore Events/.ics (e.g. git checkout, from a commit made after the last sync) "
            f"and re-run; never delete Events/.sync-state.json.{hint} "
            "--force does not override this.")
    if network:
        names_before = ics_names(vault)
        try:
            vdir_sync(config, discover=True)   # a failure here has touched nothing
        except VdirError as e:
            note_vdir_failure(args, e)
            raise
        pulled = names_before - ics_names(vault)
        calsync.prune_pulled(vault)        # a file vdirsyncer just brought back is no longer exempt
    else:
        pulled = set()
    note(args, pulled_deletions=sorted(pulled))
    pre_state = calsync.load_state(vault)
    try:
        report = calsync.reconcile(vault, tz, force=args.force, save=not network)
    except MassVanishError as e:
        note(args, vanished_count=_leading_int(str(e)), marker_written=sorted(pulled))
        if pulled:
            calsync.record_pulled(vault, pulled)   # lets a --force re-run past the integrity check
        raise CalSyncError(f"{e}. Re-run `calendar sync --force` only if those deletions "
                           "are real.") from e
    note(args, report=report_outcome(report))
    if pulled:
        # Recorded before the push and dropped below once consumed: if anything fails in
        # between, the next run still knows these files were the calendar's deletions.
        calsync.record_pulled(vault, pulled)
    pushed_away: list[str] = []
    if network:
        before = calsync.ics_snapshot(vault)
        try:
            vdir_sync(config, phase="push")
        except VdirError as e:
            note_vdir_failure(args, e)
            args.runlog.message = str(e)
            # vdirsyncer may have removed files (a phone deletion landing mid-push) before it
            # failed. Record them as the calendar's deletions, so the next run cancels those
            # notes instead of refusing on a missing file (R-1). State is not saved here, so
            # their pre-reconcile entries stay as they were.
            vanished = set(before) - set(calsync.ics_snapshot(vault))
            if vanished:
                calsync.record_pulled(vault, vanished)
            outcome = report_outcome(report)
            not_pushed, outcome["ics_written"] = outcome["ics_written"], []
            note(args, report=outcome, ics_not_pushed=not_pushed,
                 marker_written=sorted(vanished))
            print_report(report, False, push_failed=True)
            calsync.save_seq_floor(vault, report.state)
            print(f"error: {e}\nlocal notes are updated; the calendar push failed; the next sync "
                  "will retry, and any edits made on phones meanwhile will be flagged as "
                  "conflicts, not overwritten.", file=sys.stderr)
            return 1
        pushed_away = calsync.settle_push(report, pre_state, before, calsync.ics_snapshot(vault))
        if report.changed_during_push:
            note(args, report=report_outcome(report),
                 changed_during_push=[{"title": t, "uid": u}
                                      for t, u in report.changed_during_push])
        calsync.save_state(vault, report.state)   # advances only once the push succeeded
    calsync.clear_pulled(vault, keep_uids=report.skipped)
    if pushed_away:
        calsync.record_pulled(vault, set(pushed_away))   # cancelled on the next run (I1)
    note(args, marker_kept=sorted(report.skipped), marker_written=pushed_away)
    print_report(report, network)
    return 0


def cmd_calendar_resolve(args) -> int:
    calsync = import_calsync()
    tz, _ = calendar_config(args.vault)
    with calsync.sync_lock(Path(args.vault)):
        calsync.resolve(Path(args.vault), args.event, args.keep, tz)
    note(args, event=args.event, keep=args.keep)
    print(f"resolved {args.event!r}: kept the {args.keep}; run `calendar sync` to propagate")
    return 0


def cmd_serve(args) -> int:
    from household.web import make_server
    vault = Path(args.vault)
    if not vault.is_dir():
        raise ConfigError(f"{vault} is not a directory")
    try:
        server = make_server(vault, args.host, args.port)
    except OSError as e:
        raise ConfigError(f"cannot listen on {args.host}:{args.port}: {e}") from e
    port = server.server_address[1]
    finish(args.runlog, args.vault, "ok", 0, f"serving on {args.host}:{port}")
    args.logged_at_start = True        # the one startup line is written; _finish must not add another
    print(f"serving http://{args.host}:{port}/", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="household")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("init", help="create a new household vault from the template")
    p.add_argument("--vault", default=".", help="vault directory (default: current)")
    p.set_defaults(func=cmd_init)
    p = sub.add_parser("open", help="record the opening balance (once)")
    p.add_argument("--vault", default=".")
    p.add_argument("--date", required=True, help="YYYY-MM-DD")
    p.add_argument("--balance", required=True,
                   help="may be 0 or negative; write a negative as --balance=-$5")
    p.set_defaults(func=cmd_open)
    p = sub.add_parser("contribute", help="record money a member put into the shared account")
    p.add_argument("--vault", default=".")
    p.add_argument("--member", required=True)
    p.add_argument("--amount", required=True)
    p.add_argument("--date", help="YYYY-MM-DD (default: today)")
    p.set_defaults(func=cmd_contribute)
    p = sub.add_parser("pay", help="record a bill payment and advance the bill")
    p.add_argument("bill", help="bill title or file name")
    p.add_argument("--vault", default=".")
    p.add_argument("--amount", help="default: the bill's amount")
    p.add_argument("--from", dest="payer", help="shared or a member (default: the bill's paid_from)")
    p.add_argument("--date", help="YYYY-MM-DD (default: today)")
    p.add_argument("--again", action="store_true",
                   help="record an extra charge: allowed even if already paid this cycle, "
                        "and does not advance the due date")
    p.set_defaults(func=cmd_pay)
    p = sub.add_parser("reconcile", help="compare the bank's stated balance with the ledger")
    p.add_argument("--vault", default=".")
    p.add_argument("--balance", required=True,
                   help="may be 0 or negative; write a negative as --balance=-$5")
    p.add_argument("--date", help="YYYY-MM-DD (default: today)")
    p.set_defaults(func=cmd_reconcile)
    p = sub.add_parser("bulletin", help="print the house bulletin (--posted records it as sent)")
    p.add_argument("--vault", default=".")
    p.add_argument("--days", type=int, default=14, help="bill window in days (default 14)")
    p.add_argument("--date", help="YYYY-MM-DD (default: today)")
    p.add_argument("--posted", action="store_true", help="also record today as the last bulletin")
    p.set_defaults(func=cmd_bulletin)
    p = sub.add_parser("forecast", help="expense-only forecast from queued bills")
    p.add_argument("--vault", default=".")
    p.add_argument("--months", type=int, default=3, help="months ahead (default 3)")
    p.add_argument("--date", help="YYYY-MM-DD (default: today)")
    p.set_defaults(func=cmd_forecast)
    p = sub.add_parser("event", help="event notes (the calendar's source of truth)")
    esub = p.add_subparsers(dest="event_command", required=True)
    e = esub.add_parser("add", help="create an event note")
    e.add_argument("--vault", default=".")
    e.add_argument("--title", required=True)
    e.add_argument("--start", required=True, help="YYYY-MM-DD (all day) or 'YYYY-MM-DD HH:MM'")
    e.add_argument("--end", help="same form as --start")
    e.add_argument("--location")
    e.add_argument("--description")
    e.add_argument("--rrule", help="RFC 5545 recurrence rule, e.g. FREQ=WEEKLY;BYDAY=MO")
    e.set_defaults(func=cmd_event_add)
    p = sub.add_parser("calendar", help="two-way calendar sync (vdirsyncer)")
    csub = p.add_subparsers(dest="calendar_command", required=True)
    c = csub.add_parser("sync", help="pull, reconcile notes with the calendar, push")
    c.add_argument("--vault", default=".")
    c.add_argument("--no-network", action="store_true",
                   help="reconcile only; do not run vdirsyncer")
    c.add_argument("--force", action="store_true",
                   help="allow cancelling many events that vanished from the calendar folder at "
                        "once (lifts only that guard; never passes --force-delete to vdirsyncer)")
    c.set_defaults(func=cmd_calendar_sync)
    c = csub.add_parser("resolve", help="settle an event changed on both sides")
    c.add_argument("event", help="event title, file name or uid")
    c.add_argument("--keep", required=True, choices=["note", "calendar"])
    c.add_argument("--vault", default=".")
    c.set_defaults(func=cmd_calendar_resolve)
    p = sub.add_parser("serve", help="read-only web reader for the household SOPs")
    p.add_argument("--vault", default=".")
    p.add_argument("--host", default="0.0.0.0")
    p.add_argument("--port", type=int, default=7860)
    p.set_defaults(func=cmd_serve)
    return parser


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    args.runlog = log = RunLog(args)
    try:
        code = args.func(args)
    except (BillError, BulletinError, CalSyncError, ConfigError, EventError,
            JournalError, MoneyError, VdirError) as e:
        print(f"error: {e}", file=sys.stderr)
        status = "error" if isinstance(e, VdirError) else "refused"
        if isinstance(e, MassVanishError):
            log.outcome.setdefault("vanished_count", _leading_int(str(e)))
        _finish(args, log, status, 1, str(e))
        return 1
    except BaseException as e:             # logged as an error; the original crash still propagates
        if not isinstance(e, (KeyboardInterrupt, SystemExit)):
            _finish(args, log, "error", 1, f"{type(e).__name__}: {e}")
        raise
    _finish(args, log, "ok" if code == 0 else "error", code)
    return code


def _finish(args, log: RunLog, status: str, code: int, message: str = "") -> None:
    if getattr(args, "logged_at_start", False):
        return
    vault = getattr(args, "log_vault", None)
    if vault is None and args.command == "init":
        return                         # a failed init must not write into a directory that is not a vault
    finish(log, vault or args.vault, status, code, message)


if __name__ == "__main__":
    sys.exit(main())
