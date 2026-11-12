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
from household.events import (Event, EventError, check_rrule, check_span, new_uid,
                              validate_event_text,
                              parse_when, write_event)
from household.forecast import expense_forecast
from household.journal import (JournalError, Posting, Transaction, append_transactions,
                               format_amount, has_transactions)
from household.money import MoneyError, parse_amount, parse_balance, validate_text
from household.reconcile import reconcile
from household.calsync import (CalSyncError, MassVanishError, SyncReport,
                               check_local_integrity, clear_pulled,
                               prune_pulled, record_pulled, save_seq_floor, save_state)
from household.calsync import reconcile as calendar_reconcile
from household.calsync import resolve as calendar_resolve
from household.vdir import VdirError, run_vdirsyncer

TEMPLATE = Path(__file__).resolve().parent.parent / "template"


def cmd_init(args) -> int:
    target = Path(args.vault)
    if target.exists() and (not target.is_dir() or any(target.iterdir())):
        print(f"error: {target} exists and is not an empty directory", file=sys.stderr)
        return 1
    shutil.copytree(TEMPLATE, target, dirs_exist_ok=True)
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
    print(f"recorded {amount} from {args.member}")
    return 0


def cmd_pay(args) -> int:
    cfg: Config = load_config(args.vault)
    bill = find_bill(load_bills(args.vault), args.bill)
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
    description = validate_text(bill.title, "title")
    append_transactions(journal_path(args.vault), [Transaction(
        when, description,
        [Posting(f"expenses:house:{bill.category}", amount), Posting(source)],
        comment=f"bill:{bill.path.stem}")])
    try:
        mark_paid(bill, when, advance=not args.again)
    except (OSError, ValueError) as e:
        print(f"error: payment WAS recorded in {journal_path(args.vault)} but updating "
              f"{bill.path} failed ({e}); edit last_paid/goal_date/status in the note by hand",
              file=sys.stderr)
        return 1
    print(f"paid {bill.title}: {amount} from {payer}")
    return 0


def cmd_reconcile(args) -> int:
    stated = parse_balance(args.balance)
    on = parse_date(args.date) if args.date else date.today()
    r = reconcile(Path(args.vault), stated, on)
    if r.matched:
        print(f"matched: ledger and bank agree at {r.computed} on {on}")
    else:
        print(f"not matched: bank {r.stated}, ledger {r.computed}; flagged in Ledger/mismatches.md")
    return 0


def cmd_bulletin(args) -> int:
    on = parse_date(args.date) if args.date else date.today()
    text = render_bulletin(Path(args.vault), on, args.days)
    if args.posted:
        record_posted(Path(args.vault), on)
    print(text, end="")
    return 0


def cmd_forecast(args) -> int:
    on = parse_date(args.date) if args.date else date.today()
    if args.months < 1:
        raise MoneyError("--months must be at least 1")
    for label, amount in expense_forecast(Path(args.vault), on, args.months):
        print(f"{label}: {format_amount(amount)}")
    return 0


def cmd_event_add(args) -> int:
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
                         "Events/.ics (e.g. git checkout) and re-run. Never use vdirsyncer "
                         "--force-delete.")
    if side == "remote":
        return VdirError(f"{text}\nthe shared calendar appears empty: confirm in the calendar app "
                         "before doing anything; see SOPs/calendar.md. Never use vdirsyncer "
                         "--force-delete.")
    return VdirError(f"{text}\nvdirsyncer refused because a side was emptied; stopping. Never use "
                     "vdirsyncer --force-delete; see SOPs/calendar.md.")


def vdir_sync(config: Path, *, discover: bool = False) -> None:
    """One handler for every vdirsyncer sync. With discover=True it runs `discover` once if
    vdirsyncer says the pair was never discovered (the only text match left: vdirsyncer
    exposes no exit code for it)."""
    try:
        try:
            run_vdirsyncer(config, "sync")
        except VdirError as e:
            if not (discover and "vdirsyncer discover" in str(e)):
                raise
            run_vdirsyncer(config, "discover")
            run_vdirsyncer(config, "sync")
    except VdirError as e:
        raise vdir_failure(e, config) from e


def print_report(r: SyncReport, pushed: bool = False) -> None:
    lines = [("created note", r.notes_created), ("updated note", r.notes_updated),
             ("wrote calendar copy", r.ics_written), ("cancelled", r.cancelled),
             ("recreated note", r.notes_recreated)]
    for label, items in lines:
        if items:
            print(f"{label}: {', '.join(items)}")
    for item in r.conflicts:
        print(f"conflict: {item} changed on both sides; resolve with "
              f"`calendar resolve {item!r} --keep note|calendar`")
    for w in r.warnings:
        print(f"warning: {w}")
    if not any(items for _, items in lines) and not r.conflicts and not r.warnings:
        print("calendar synced" if pushed else "calendar already in sync")


def ics_names(vault: Path) -> set[str]:
    folder = vault / "Events" / ".ics"
    return {p.name for p in folder.glob("*.ics") if not p.name.startswith(".")}


def cmd_calendar_sync(args) -> int:
    vault = Path(args.vault)
    tz, config = calendar_config(args.vault)
    network = not args.no_network
    # A recorded .ics missing locally is a lost file, not a calendar deletion: vdirsyncer
    # would push it, and a reconcile would cancel the note. Checked in every mode, ignoring
    # --force. Only files vdirsyncer itself removed (the marker) are exempt.
    prune_pulled(vault)
    missing = check_local_integrity(vault)
    if missing:
        shown = ", ".join(missing[:5]) + (" ..." if len(missing) > 5 else "")
        raise CalSyncError(
            f"{len(missing)} calendar file(s) recorded as synced are missing from "
            f"Events/.ics ({shown}); stopping before anything is changed or pushed. "
            "Restore Events/.ics (e.g. git checkout) and re-run. --force does not override this.")
    if network:
        names_before = ics_names(vault)
        vdir_sync(config, discover=True)   # a failure here has touched nothing
        pulled = names_before - ics_names(vault)
        prune_pulled(vault)                # a file vdirsyncer just brought back is no longer exempt
    else:
        pulled = set()
    try:
        report = calendar_reconcile(vault, tz, force=args.force, save=not network)
    except MassVanishError as e:
        if pulled:
            record_pulled(vault, pulled)   # lets a --force re-run past the integrity check
        raise CalSyncError(f"{e}. Re-run `calendar sync --force` only if those deletions "
                           "are real.") from e
    if network:
        try:
            vdir_sync(config)
        except VdirError as e:
            print_report(report, False)
            save_seq_floor(vault, report.state)
            print(f"error: {e}\nlocal notes are updated; the calendar push failed; the next sync "
                  "will retry, and any edits made on phones meanwhile will be flagged as "
                  "conflicts, not overwritten.", file=sys.stderr)
            return 1
        save_state(vault, report.state)    # the state advances only once the push succeeded
    clear_pulled(vault)
    print_report(report, network)
    return 0


def cmd_calendar_resolve(args) -> int:
    tz, _ = calendar_config(args.vault)
    calendar_resolve(Path(args.vault), args.event, args.keep, tz)
    print(f"resolved {args.event!r}: kept the {args.keep}; run `calendar sync` to propagate")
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
    return parser


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except (BillError, BulletinError, CalSyncError, ConfigError, EventError,
            JournalError, MoneyError, VdirError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
