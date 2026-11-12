"""House bulletin: plain text for pasting into a chat app.

It reports what was covered, never what is missing: no per-member balances, no shortfalls.
A member's name appears only as the payer of a bill ("paid by bob")."""
import csv
import io
import os
import re
from dataclasses import dataclass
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
EXPENSE_PREFIX = "expenses:house:"
LOG_RE = re.compile(r"(\d{4}-\d{2}-\d{2})(?: (\d+))?")


def _journal(vault: Path) -> Path:
    return Path(vault) / "Ledger" / "house.journal"


def _log(vault: Path) -> Path:
    return Path(vault) / "Ledger" / "bulletins.log"


class BulletinError(Exception):
    pass


@dataclass
class Posted:
    """One bulletins.log line: the bulletin's date and the highest journal txnidx it saw.
    idx is None for old date-only lines, which fall back to the date filter."""
    on: date
    idx: int | None


def last_posted(vault: Path) -> Posted | None:
    path = _log(vault)
    if not path.exists():
        return None
    lines = [ln.strip() for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    if not lines:
        return None
    m = LOG_RE.fullmatch(lines[-1])
    try:
        if not m:
            raise ValueError
        return Posted(date.fromisoformat(m.group(1)), int(m.group(2)) if m.group(2) else None)
    except ValueError as e:
        raise BulletinError(f"{path}: last line is not 'YYYY-MM-DD [txnidx]': "
                            f"{lines[-1]!r}") from e


def max_txnidx(vault: Path) -> int:
    """Highest transaction index in the journal. hledger numbers transactions in file
    order and the journal is append-only, so a later write always gets a higher index."""
    out = run_hledger(_journal(vault), "print", "-O", "csv")
    return max((int(row["txnidx"]) for row in csv.DictReader(io.StringIO(out))), default=0)


def record_posted(vault: Path, today: date) -> None:
    """Append 'today maxidx'; rewrite via temp + replace so a crash cannot leave a torn line."""
    last = last_posted(vault)
    if last is not None and today < last.on:
        raise BulletinError(f"last bulletin was posted {last.on.isoformat()}; "
                            f"refusing to record the earlier date {today.isoformat()}")
    idx = max_txnidx(vault)
    path = _log(vault)
    old = path.read_text(encoding="utf-8") if path.exists() else ""
    if old and not old.endswith("\n"):
        old += "\n"
    tmp = path.with_name(f".{path.name}.tmp")
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(f"{old}{today.isoformat()} {idx}\n")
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


def _is_new(when: date, idx: int, last: Posted | None, today: date) -> bool:
    """Covered = not yet reported and not in the future. The last bulletin reported every
    transaction with date <= last.on and txnidx <= last.idx, so anything outside that box
    is new: a higher idx catches a payment recorded late with an earlier date, and a later
    date catches a future-dated entry that was skipped then and has now come due."""
    if when > today:
        return False
    if last is None:
        return True
    if last.idx is None:  # old date-only log line
        return when > last.on
    return idx > last.idx or when > last.on


def _covered(vault: Path, last: Posted | None, today: date, shared_account: str) -> list[str]:
    out = run_hledger(_journal(vault), "print", "expenses:house", "-O", "csv")
    txns: dict[str, list[dict]] = {}
    for row in csv.DictReader(io.StringIO(out)):
        txns.setdefault(row["txnidx"], []).append(row)
    lines = []
    for idx, rows in txns.items():
        when = date.fromisoformat(rows[0]["date"])
        if not _is_new(when, int(idx), last, today):
            continue
        expenses = [r for r in rows if r["account"].startswith(EXPENSE_PREFIX)]
        if not expenses:
            continue
        amount = sum((Decimal(r["amount"].replace(",", "")) for r in expenses), Decimal("0"))
        sources = {r["account"] for r in rows if not r["account"].startswith(EXPENSE_PREFIX)}
        text = f"{rows[0]['description']} · {format_amount(amount)}"
        if len(sources) == 1:
            source = next(iter(sources))
            if source == shared_account:
                text += " · paid by shared account"
            elif source.startswith(MEMBER_PREFIX):
                text += f" · paid by {source[len(MEMBER_PREFIX):]}"
        lines.append((when, text))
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
        else:  # flagged, never hidden: an unreadable line still raises the flag
            flags.append("⚠️ Bank and ledger disagree (see Ledger/mismatches.md)")
    if flags:
        out += [""] + flags
    out += ["", f"Bills in the next {days} days:"]
    horizon = today + timedelta(days=days)
    due = sorted((b for b in load_bills(vault)
                  if b.status == "queued" and b.goal_date <= horizon),
                 key=lambda b: (b.goal_date, b.title))
    out += [f"{_short_date(b.goal_date)} · {b.title} · {format_amount(b.amount)}" for b in due] \
        or ["No bills due."]
    out += ["", "Covered since last bulletin:"]
    out += _covered(vault, last_posted(vault), today, cfg.shared_account) or ["Nothing new."]
    return "\n".join(out) + "\n"
