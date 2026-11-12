"""CLI: python -m household <command> --vault <path>. Later tasks add more subcommands."""
import argparse
import shutil
import sys
from datetime import date
from pathlib import Path

from household.config import Config, ConfigError, load_config
from household.journal import (JournalError, Posting, Transaction, append_transactions,
                               has_transactions)
from household.money import MoneyError, parse_amount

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
    amount = parse_amount(args.balance)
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


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="household")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("init", help="create a new household vault from the template")
    p.add_argument("--vault", default=".", help="vault directory (default: current)")
    p.set_defaults(func=cmd_init)
    p = sub.add_parser("open", help="record the opening balance (once)")
    p.add_argument("--vault", default=".")
    p.add_argument("--date", required=True, help="YYYY-MM-DD")
    p.add_argument("--balance", required=True)
    p.set_defaults(func=cmd_open)
    p = sub.add_parser("contribute", help="record money a member put into the shared account")
    p.add_argument("--vault", default=".")
    p.add_argument("--member", required=True)
    p.add_argument("--amount", required=True)
    p.add_argument("--date", help="YYYY-MM-DD (default: today)")
    p.set_defaults(func=cmd_contribute)
    return parser


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except (ConfigError, JournalError, MoneyError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
