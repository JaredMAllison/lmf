import hashlib
from datetime import date
from decimal import Decimal

from household.forecast import expense_forecast, periodic_rules
from household.bills import load_bills
from household.__main__ import main
from tests.conftest import requires_hledger

TODAY = date(2026, 11, 12)


def _bill(vault, stem, goal, amount, recurrence, status="queued", day=None):
    due = f"due_day: {day or goal.day}\n" if recurrence in ("monthly", "quarterly", "yearly") else ""
    (vault / "Bills" / f"{stem}.md").write_text(
        f"---\ntitle: {stem}\npayee: Acme\namount: {amount}\ncategory: utilities\n"
        f"recurrence: {recurrence}\n{due}goal_date: {goal.isoformat()}\n"
        f"paid_from: shared\nstatus: {status}\n---\nbody\n")


def _snapshot(vault):
    return {str(p.relative_to(vault)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(vault.rglob("*")) if p.is_file()}


@requires_hledger
def test_forecast_monthly_and_yearly(vault):
    _bill(vault, "rent-a", date(2026, 11, 20), "100.00", "monthly")
    _bill(vault, "insurance", date(2026, 12, 20), "120.00", "yearly")
    rows = dict(expense_forecast(vault, TODAY, 3))
    assert rows["Nov 2026"] == Decimal("100.00")
    assert rows["Dec 2026"] == Decimal("220.00")
    assert rows["Jan 2027"] == Decimal("100.00")
    assert rows["Feb 2027"] == Decimal("100.00")
    assert rows["Total"] == Decimal("520.00")


@requires_hledger
def test_forecast_months_without_bills_are_zero_and_cancelled_excluded(vault):
    _bill(vault, "gone", date(2026, 11, 20), "100.00", "monthly", status="cancelled")
    _bill(vault, "later", date(2027, 2, 10), "30.00", "once")
    _bill(vault, "past", date(2026, 11, 1), "9.00", "once")
    rows = expense_forecast(vault, TODAY, 3)
    assert [r[0] for r in rows] == ["Nov 2026", "Dec 2026", "Jan 2027", "Feb 2027", "Total"]
    assert [r[1] for r in rows] == [Decimal("0.00")] * 3 + [Decimal("30.00")] * 2


@requires_hledger
def test_forecast_day_31_bill_counts_every_month(vault):
    _bill(vault, "late", date(2026, 12, 31), "10.00", "monthly", day=31)
    rows = dict(expense_forecast(vault, TODAY, 3))
    assert rows["Feb 2027"] == Decimal("10.00") and rows["Total"] == Decimal("30.00")


@requires_hledger
def test_forecast_writes_nothing(vault):
    _bill(vault, "rent-a", date(2026, 11, 20), "100.00", "monthly")
    before = _snapshot(vault)
    expense_forecast(vault, TODAY, 3)
    assert _snapshot(vault) == before


@requires_hledger
def test_forecast_has_no_income_lines(vault):
    _bill(vault, "rent-a", date(2026, 11, 20), "100.00", "monthly")
    rules = periodic_rules(load_bills(vault), "assets:shared-checking", TODAY, date(2027, 2, 28))
    assert "~ monthly from" in rules
    out = " ".join(label for label, _ in expense_forecast(vault, TODAY, 3))
    assert "assets:" not in out and "equity:" not in out


@requires_hledger
def test_cli_forecast(vault, capsys):
    _bill(vault, "rent-a", date(2026, 11, 20), "100.00", "monthly")
    assert main(["forecast", "--vault", str(vault), "--months", "1", "--date", "2026-11-12"]) == 0
    assert capsys.readouterr().out.splitlines() == ["Nov 2026: $100.00", "Dec 2026: $100.00",
                                                    "Total: $200.00"]


@requires_hledger
def test_forecast_ignores_real_journal_entries(vault):
    from decimal import Decimal as D
    from household.journal import Posting, Transaction, append_transactions
    append_transactions(vault / "Ledger" / "house.journal", [Transaction(
        date(2026, 11, 2), "Already paid",
        [Posting("expenses:house:utilities", D("999.00")), Posting("assets:shared-checking")])])
    assert dict(expense_forecast(vault, TODAY, 1))["Total"] == D("0.00")
