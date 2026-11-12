"""Reconciliation: compare the bank's stated balance to the ledger. Flag, never correct."""
import csv
import io
import os
import re
import tempfile
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path

from household.config import load_config
from household.journal import (Posting, Transaction, append_transactions, balance,
                               format_amount, run_hledger)

DESCRIPTION = "Reconciled with bank"
OPEN_RE = re.compile(r"- \[ \] .*")


@dataclass
class ReconcileResult:
    matched: bool
    computed: Decimal
    stated: Decimal


def _journal(vault: Path) -> Path:
    return Path(vault) / "Ledger" / "house.journal"


def _mismatch_file(vault: Path) -> Path:
    return Path(vault) / "Ledger" / "mismatches.md"


def _read_lines(vault: Path) -> list[str]:
    path = _mismatch_file(vault)
    return path.read_text(encoding="utf-8").splitlines() if path.exists() else []


def _write_atomic(path: Path, lines: list[str]) -> None:
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=".mismatches-", suffix=".tmp")
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def open_mismatches(vault: Path) -> list[str]:
    return [ln for ln in _read_lines(vault) if OPEN_RE.fullmatch(ln)]


def last_reconciled(vault: Path) -> date | None:
    out = run_hledger(_journal(vault), "print", f"desc:^{DESCRIPTION}$", "-O", "csv")
    dates = [date.fromisoformat(row["date"]) for row in csv.DictReader(io.StringIO(out))]
    return max(dates) if dates else None


def reconcile(vault: Path, stated: Decimal, on: date) -> ReconcileResult:
    cfg = load_config(vault)
    j = _journal(vault)
    computed = balance(j, cfg.shared_account, as_of=on)
    if computed == stated:
        append_transactions(j, [Transaction(on, DESCRIPTION, [
            Posting(cfg.shared_account, Decimal("0.00"), assertion=stated)])])
        lines = _read_lines(vault)
        if any(OPEN_RE.fullmatch(ln) for ln in lines):
            lines = [f"- [x]{ln[5:]} resolved {on.isoformat()}" if OPEN_RE.fullmatch(ln) else ln
                     for ln in lines]
            _write_atomic(_mismatch_file(vault), lines)
        return ReconcileResult(True, computed, stated)
    lines = _read_lines(vault)
    lines.append(f"- [ ] {on.isoformat()} stated {format_amount(stated)}, "
                 f"ledger {format_amount(computed)}, difference {format_amount(stated - computed)}")
    _write_atomic(_mismatch_file(vault), lines)
    return ReconcileResult(False, computed, stated)
