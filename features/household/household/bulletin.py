"""House bulletin: plain text for pasting into a chat app.

It reports what was covered, never what is missing: no per-member balances, no shortfalls.
A member's name appears only as the payer of a bill ("paid by bob")."""
import csv
import io
import os
import re
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from household.bills import load_bills
from household.config import load_config
from household.journal import balance, format_amount, run_hledger
from household.reconcile import last_reconciled, open_mismatches

WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August",
          "September", "October", "November", "December"]
MISMATCH_RE = re.compile(r"- \[ \] (\d{4}-\d{2}-\d{2}) stated .*, difference (-?\$[\d,]+\.\d{2})")
MEMBER_PREFIX = "equity:members:"


def _journal(vault: Path) -> Path:
    return Path(vault) / "Ledger" / "house.journal"


def _log(vault: Path) -> Path:
    return Path(vault) / "Ledger" / "bulletins.log"


def last_posted(vault: Path) -> date | None:
    path = _log(vault)
    if not path.exists():
        return None
    lines = [ln.strip() for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    return date.fromisoformat(lines[-1]) if lines else None


def record_posted(vault: Path, today: date) -> None:
    """Append today's date; rewrite via temp + replace so a crash cannot leave a torn line."""
    path = _log(vault)
    old = path.read_text(encoding="utf-8") if path.exists() else ""
    if old and not old.endswith("\n"):
        old += "\n"
    tmp = path.with_name(f".{path.name}.tmp")
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(old + today.isoformat() + "\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def _long_date(d: date) -> str:
    return f"{WEEKDAYS[d.weekday()]}, {MONTHS[d.month - 1]} {d.day}"


def _short_date(d: date) -> str:
    return f"{MONTHS[d.month - 1][:3]} {d.day}"


def _covered(vault: Path, after: date | None, shared_account: str) -> list[str]:
    out = run_hledger(_journal(vault), "print", "expenses:house", "-O", "csv")
    txns: dict[str, list[dict]] = {}
    for row in csv.DictReader(io.StringIO(out)):
        txns.setdefault(row["txnidx"], []).append(row)
    lines = []
    for rows in txns.values():
        when = date.fromisoformat(rows[0]["date"])
        if after is not None and when <= after:
            continue
        expense = next((r for r in rows if r["account"].startswith("expenses:house:")), None)
        if expense is None:
            continue
        source = next((r["account"] for r in rows if r is not expense), shared_account)
        payer = source[len(MEMBER_PREFIX):] if source.startswith(MEMBER_PREFIX) else "shared account"
        amount = format_amount(Decimal(expense["amount"].replace(",", "")))
        lines.append((when, f"{expense['description']} · {amount} · paid by {payer}"))
    return [text for _, text in sorted(lines, key=lambda t: t[0])]


def render_bulletin(vault: Path, today: date, days: int = 14) -> str:
    cfg = load_config(vault)
    j = _journal(vault)
    out = [f"House bulletin — {_long_date(today)}", ""]
    rec = last_reconciled(vault)
    label = f"last reconciled {rec.isoformat()}" if rec else "not yet reconciled"
    out.append(f"Shared account: {format_amount(balance(j, cfg.shared_account, as_of=today))} ({label})")
    flags = []
    for line in open_mismatches(vault):
        m = MISMATCH_RE.fullmatch(line)
        if m:
            diff = format_amount(abs(Decimal(m.group(2).replace("$", "").replace(",", ""))))
            flags.append(f"⚠️ Bank and ledger disagree by {diff} since {m.group(1)}")
    if flags:
        out += [""] + flags
    out += ["", f"Bills in the next {days} days:"]
    horizon = today + timedelta(days=days)
    due = sorted((b for b in load_bills(vault)
                  if b.status == "queued" and today <= b.goal_date <= horizon),
                 key=lambda b: (b.goal_date, b.title))
    out += [f"{_short_date(b.goal_date)} · {b.title} · {format_amount(b.amount)}" for b in due] \
        or ["No bills due."]
    out += ["", "Covered since last bulletin:"]
    out += _covered(vault, last_posted(vault), cfg.shared_account) or ["Nothing new."]
    return "\n".join(out) + "\n"
