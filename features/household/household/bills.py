"""Bill notes: markdown with YAML frontmatter. Load, advance the due date, mark paid.

mark_paid edits frontmatter lines textually so the body and every other key survive
byte-for-byte; round-tripping through a YAML dumper would reorder and reformat them."""
import calendar
import os
import re
import tempfile
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import yaml

from household.config import load_config
from household.money import MoneyError, parse_amount, validate_text

RECURRENCES = ("once", "weekly", "biweekly", "monthly", "quarterly", "yearly")
MONTHLY_STEP = {"monthly": 1, "quarterly": 3, "yearly": 12}
REQUIRED = ("title", "payee", "amount", "category", "recurrence", "goal_date", "paid_from")


class BillError(Exception):
    pass


@dataclass
class Bill:
    path: Path | None
    title: str
    payee: str
    amount: Decimal
    category: str
    recurrence: str
    due_day: int | None
    goal_date: date
    paid_from: str
    status: str
    last_paid: date | None


def _split_frontmatter(text: str, path) -> tuple[str, int]:
    """Return (frontmatter text, end offset of frontmatter block incl. closing fence line)."""
    m = re.match(r"---\r?\n(.*?\r?\n)?---[ \t]*(\r?\n|$)", text, re.DOTALL)
    if not m:
        raise BillError(f"{path}: no frontmatter")
    return m.group(1) or "", m.end()


def _as_date(value, field: str, path) -> date | None:
    if value is None or value == "":
        return None
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value))
    except ValueError as e:
        raise BillError(f"{path}: {field} is not a date (YYYY-MM-DD): {value!r}") from e


def load_bill(path: Path, members: list[str], categories: list[str]) -> Bill:
    text = path.read_bytes().decode("utf-8")
    fm, _ = _split_frontmatter(text, path)
    try:
        data = yaml.safe_load(fm) or {}
    except yaml.YAMLError as e:
        raise BillError(f"{path}: unreadable frontmatter: {e}") from e
    if not isinstance(data, dict):
        raise BillError(f"{path}: frontmatter must be a mapping")
    for key in REQUIRED:
        if data.get(key) in (None, ""):
            raise BillError(f"{path}: missing field {key!r}")
    recurrence = str(data["recurrence"])
    if recurrence not in RECURRENCES:
        raise BillError(f"{path}: unknown recurrence {recurrence!r}")
    category = str(data["category"])
    if category not in categories:
        raise BillError(f"{path}: unknown category {category!r}")
    paid_from = str(data["paid_from"])
    if paid_from != "shared" and paid_from not in members:
        raise BillError(f"{path}: unknown payer {paid_from!r}")
    due_day = data.get("due_day")
    if recurrence in MONTHLY_STEP:
        if not isinstance(due_day, int) or isinstance(due_day, bool) or not 1 <= due_day <= 31:
            raise BillError(f"{path}: {recurrence} bills need due_day between 1 and 31")
    else:
        due_day = None
    try:
        title = validate_text(str(data["title"]), "title")
        payee = validate_text(str(data["payee"]), "payee")
        amount = parse_amount(str(data["amount"]))
    except MoneyError as e:
        raise BillError(f"{path}: {e}") from e
    goal = _as_date(data["goal_date"], "goal_date", path)
    return Bill(path=path, title=title, payee=payee, amount=amount, category=category,
                recurrence=recurrence, due_day=due_day, goal_date=goal, paid_from=paid_from,
                status=str(data.get("status") or "queued"),
                last_paid=_as_date(data.get("last_paid"), "last_paid", path))


def load_bills(vault: Path) -> list[Bill]:
    cfg = load_config(vault)
    folder = Path(vault) / "Bills"
    if not folder.is_dir():
        return []
    return [load_bill(p, cfg.members, cfg.categories)
            for p in sorted(folder.glob("*.md")) if not p.name.startswith("_")]


def _shift_months(d: date, months: int, due_day: int) -> date:
    idx = d.year * 12 + (d.month - 1) + months
    year, month = divmod(idx, 12)
    month += 1
    return date(year, month, min(due_day, calendar.monthrange(year, month)[1]))


def next_due(bill: Bill) -> date | None:
    if bill.recurrence == "once":
        return None
    if bill.recurrence == "weekly":
        return bill.goal_date + timedelta(days=7)
    if bill.recurrence == "biweekly":
        return bill.goal_date + timedelta(days=14)
    return _shift_months(bill.goal_date, MONTHLY_STEP[bill.recurrence], bill.due_day)


def previous_due(bill: Bill) -> date | None:
    """Inverse of next_due: the due date one cycle before goal_date."""
    if bill.recurrence == "once":
        return None
    if bill.recurrence == "weekly":
        return bill.goal_date - timedelta(days=7)
    if bill.recurrence == "biweekly":
        return bill.goal_date - timedelta(days=14)
    return _shift_months(bill.goal_date, -MONTHLY_STEP[bill.recurrence], bill.due_day)


def already_paid(bill: Bill) -> bool:
    """True if last_paid already covers this bill's current cycle.

    A payment made for a cycle advances goal_date, so the payment lands just *before* the
    new cycle's start (previous due date), and a double-tap would otherwise slip through.
    The cycle is therefore counted from one due date earlier: last_paid in
    (previous due of previous due, goal_date]. A late payment for the prior cycle can trip
    this; --again overrides."""
    if bill.last_paid is None:
        return False
    if bill.recurrence == "once":
        return True
    prev = previous_due(bill)
    earlier = Bill(**{**bill.__dict__, "goal_date": prev})
    return previous_due(earlier) < bill.last_paid <= bill.goal_date


def find_bill(bills: list[Bill], query: str) -> Bill:
    q = (query or "").strip().casefold()
    hits = [b for b in bills if q in (b.title.casefold(), b.path.stem.casefold())]
    if not hits:
        hits = [b for b in bills if q and (q in b.title.casefold() or q in b.path.stem.casefold())]
    if len(hits) == 1:
        return hits[0]
    pool = hits or bills
    names = ", ".join(f"{b.title} ({b.path.stem})" for b in pool) or "none"
    what = "several bills match" if hits else "no bill matches"
    raise BillError(f"{what} {query!r}; candidates: {names}")


def _set_line(lines: list[str], key: str, value: str) -> None:
    pat = re.compile(rf"^{key}:[ \t]*([^#\r\n]*?)([ \t]+#.*?)?(\r?\n)?$")
    for i, line in enumerate(lines):
        m = pat.match(line)
        if m:
            lines[i] = f"{key}: {value}{m.group(2) or ''}{m.group(3) or chr(10)}"
            return
    if lines and not lines[-1].endswith("\n"):
        lines[-1] += "\n"
    lines.append(f"{key}: {value}\n")


def mark_paid(bill: Bill, paid_on: date) -> None:
    path = bill.path
    text = path.read_bytes().decode("utf-8")
    fm, end = _split_frontmatter(text, path)
    start = text.index(fm) if fm else text.index("\n") + 1
    nxt = next_due(bill)
    lines = fm.splitlines(keepends=True)
    _set_line(lines, "last_paid", paid_on.isoformat())
    _set_line(lines, "goal_date", (nxt or bill.goal_date).isoformat())
    if nxt is None:
        _set_line(lines, "status", "done")
    new_text = text[:start] + "".join(lines) + text[start + len(fm):]
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=".bill-", suffix=".md")
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", newline="") as f:
            f.write(new_text)
        os.chmod(tmp, path.stat().st_mode & 0o7777)
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
