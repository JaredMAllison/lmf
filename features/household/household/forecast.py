"""Expense-only forecast. Reads bills, writes periodic rules to a temp file OUTSIDE the vault,
and lets hledger --forecast expand them. No income, contributions or balance projection."""
import calendar
import csv
import io
import tempfile
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from household.bills import Bill, load_bills
from household.config import load_config
from household.journal import format_amount, run_hledger

MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
PERIODS = {"weekly": "every week", "biweekly": "every 2 weeks", "monthly": "monthly",
           "quarterly": "every 3 months", "yearly": "yearly"}
ZERO = Decimal("0.00")


def _month_label(year: int, month: int) -> str:
    return f"{MONTHS[month - 1]} {year}"


def window_end(today: date, months: int) -> date:
    idx = today.year * 12 + today.month - 1 + months
    year, m0 = divmod(idx, 12)
    return date(year, m0 + 1, calendar.monthrange(year, m0 + 1)[1])


def periodic_rules(bills: list[Bill], shared_account: str, start: date, end: date) -> str:
    """hledger rules for queued bills. Month-based rules start on min(day, 28): hledger skips
    months lacking the 29th-31st, and only monthly totals matter here, not the day."""
    out = []
    for b in bills:
        if b.status != "queued":
            continue
        postings = (f"    expenses:house:{b.category}  {format_amount(b.amount)}\n"
                    f"    {shared_account}\n")
        if b.recurrence == "once":
            if start <= b.goal_date <= end:
                # Tagged like hledger's generated entries so the report's tag query keeps it.
                out.append(f"{b.goal_date.isoformat()} forecast  ; generated-transaction:\n{postings}")
            continue
        g = b.goal_date
        if b.recurrence in ("monthly", "quarterly", "yearly"):
            g = g.replace(day=min(g.day, 28))
        out.append(f"~ {PERIODS[b.recurrence]} from {g.isoformat()}\n{postings}")
    return "\n".join(out)


def expense_forecast(vault: Path, today: date, months: int = 3) -> list[tuple[str, Decimal]]:
    cfg = load_config(vault)
    end = window_end(today, months)
    rules = periodic_rules(load_bills(vault), cfg.shared_account, today, end)
    journal = Path(vault) / "Ledger" / "house.journal"
    totals: dict[str, Decimal] = {}
    with tempfile.TemporaryDirectory(prefix="household-forecast-") as tmp:
        rules_file = Path(tmp) / "rules.journal"
        rules_file.write_text(rules or "; no queued bills\n", encoding="utf-8")
        # --forecast's end is exclusive. The tag query keeps real journal entries out, so only
        # forecast rows are counted (-b/-e would re-anchor the month columns).
        csv_text = run_hledger(journal, "-f", str(rules_file), "bal", "expenses:house",
                               "tag:generated-transaction",
                               f"--forecast={today.isoformat()}..{(end + timedelta(days=1)).isoformat()}",
                               "-M", "-O", "csv")
    rows = list(csv.reader(io.StringIO(csv_text)))
    if rows:
        header = rows[0][1:]
        for row in rows[1:]:
            if row[0] == "total":
                continue
            for col, cell in zip(header, row[1:]):
                value = Decimal(cell.replace("$", "").replace(",", "") or "0")
                totals[col] = totals.get(col, ZERO) + value
    result, total = [], ZERO
    y, m = today.year, today.month
    while (y, m) <= (end.year, end.month):
        amount = totals.get(f"{y:04d}-{m:02d}", ZERO).quantize(ZERO)
        result.append((_month_label(y, m), amount))
        total += amount
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    result.append(("Total", total.quantize(ZERO)))
    return result
