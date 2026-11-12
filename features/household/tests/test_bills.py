import os
import re
import subprocess
import sys
from datetime import date
from decimal import Decimal

import pytest

from household.bills import Bill, BillError, find_bill, load_bills, mark_paid, next_due
from household.journal import balance, run_hledger
from tests.conftest import FEATURE_ROOT, requires_hledger

BODY = "\nBody line one.\n\n## Heading\nKeep   this   exactly.  \n"


def write_bill(vault, stem="electric", title="Electric Co", recurrence="monthly", due_day=15,
               goal="2026-11-15", last_paid="", paid_from="shared", extra="", amount="120.50"):
    dd = f"due_day: {due_day}\n" if due_day is not None else ""
    text = (f"---\ntype: bill\ntitle: {title}\nstatus: queued\npayee: Electric Co\n"
            f"amount: {amount}\ncategory: utilities\nrecurrence: {recurrence}\n{dd}"
            f"{extra}goal_date: {goal}\npaid_from: {paid_from}\nlast_paid: {last_paid}\n---\n{BODY}")
    p = vault / "Bills" / f"{stem}.md"
    p.write_text(text)
    return p


def mk(recurrence, due_day, goal):
    return Bill(path=None, title="t", payee="p", amount=Decimal("1"), category="utilities",
                recurrence=recurrence, due_day=due_day, goal_date=goal, paid_from="shared",
                status="queued", last_paid=None)


def run_cli(*args):
    return subprocess.run([sys.executable, "-m", "household", *args],
                          cwd=FEATURE_ROOT, capture_output=True, text=True)


def test_next_due_month_end():
    d = next_due(mk("monthly", 31, date(2027, 1, 31)))
    assert d == date(2027, 2, 28)
    assert next_due(mk("monthly", 31, d)) == date(2027, 3, 31)


def test_next_due_yearly_and_quarterly():
    assert next_due(mk("yearly", 11, date(2026, 11, 11))) == date(2027, 11, 11)
    assert next_due(mk("quarterly", 15, date(2026, 11, 15))) == date(2027, 2, 15)


def test_next_due_weekly_biweekly_once():
    assert next_due(mk("weekly", None, date(2026, 11, 1))) == date(2026, 11, 8)
    assert next_due(mk("biweekly", None, date(2026, 11, 1))) == date(2026, 11, 15)
    assert next_due(mk("once", None, date(2026, 11, 1))) is None


def test_load_bills_skips_template_and_validates(vault):
    write_bill(vault)
    bills = load_bills(vault)
    assert [b.title for b in bills] == ["Electric Co"]
    assert bills[0].amount == Decimal("120.50")
    assert bills[0].last_paid is None


@pytest.mark.parametrize("old,new", [("recurrence: monthly", "recurrence: sometimes"),
                                     ("category: utilities", "category: bogus"),
                                     ("paid_from: shared", "paid_from: mallory"),
                                     ("payee: Electric Co\n", "")])
def test_load_bills_rejects_bad_fields_naming_file(vault, old, new):
    p = write_bill(vault)
    p.write_text(p.read_text().replace(old, new))
    with pytest.raises(BillError, match="electric.md"):
        load_bills(vault)


def test_ambiguous_bill_lists_candidates(vault):
    write_bill(vault, stem="electric", title="Electric Co")
    write_bill(vault, stem="electric-old", title="Electric Old")
    bills = load_bills(vault)
    with pytest.raises(BillError) as e:
        find_bill(bills, "elec")
    assert "Electric Co" in str(e.value) and "Electric Old" in str(e.value)
    with pytest.raises(BillError):
        find_bill(bills, "nothing")
    assert find_bill(bills, "ELECTRIC CO").path.stem == "electric"


@requires_hledger
def test_pay_by_member_records_given(vault):
    write_bill(vault)
    j = vault / "Ledger" / "house.journal"
    r = run_cli("pay", "electric", "--from", "bob", "--date", "2026-11-10", "--vault", str(vault))
    assert r.returncode == 0, r.stderr
    assert balance(j, "expenses:house:utilities") == Decimal("120.50")
    assert balance(j, "equity:members:bob") == Decimal("-120.50")
    assert balance(j, "assets:shared-checking") == Decimal("0")
    accounts = run_hledger(j, "accounts")
    assert not re.search(r"receivable|payable|owe", accounts)
    printed = run_hledger(j, "print")
    assert "Electric Co" in printed and "bill:electric" in printed


@requires_hledger
def test_pay_from_shared_and_amount_override(vault):
    write_bill(vault)
    j = vault / "Ledger" / "house.journal"
    r = run_cli("pay", "electric", "--amount", "$99", "--date", "2026-11-10", "--vault", str(vault))
    assert r.returncode == 0, r.stderr
    assert balance(j, "assets:shared-checking") == Decimal("-99.00")


@requires_hledger
def test_pay_advances_bill_preserving_body(vault):
    p = write_bill(vault, extra="custom_key:   keep me  \n")
    before = p.read_text()
    r = run_cli("pay", "electric", "--date", "2026-11-10", "--vault", str(vault))
    assert r.returncode == 0, r.stderr
    after = p.read_text()
    assert after.endswith(BODY)
    assert "goal_date: 2026-12-15\n" in after and "last_paid: 2026-11-10\n" in after
    assert "custom_key:   keep me  \n" in after
    changed = [(a, b) for a, b in zip(before.splitlines(), after.splitlines()) if a != b]
    assert len(changed) == 2


@requires_hledger
def test_pay_twice_same_cycle_refused(vault):
    write_bill(vault, due_day=31, goal="2027-01-31")
    j = vault / "Ledger" / "house.journal"
    assert run_cli("pay", "electric", "--date", "2027-01-25", "--vault", str(vault)).returncode == 0
    r = run_cli("pay", "electric", "--date", "2027-01-26", "--vault", str(vault))
    assert r.returncode != 0 and "already paid" in r.stderr
    assert balance(j, "expenses:house:utilities") == Decimal("120.50")
    r = run_cli("pay", "electric", "--date", "2027-01-26", "--again", "--vault", str(vault))
    assert r.returncode == 0, r.stderr
    assert balance(j, "expenses:house:utilities") == Decimal("241.00")


@requires_hledger
def test_pay_next_cycle_on_cadence_allowed(vault):
    p = write_bill(vault, due_day=31, goal="2027-01-31")
    assert run_cli("pay", "electric", "--date", "2027-01-25", "--vault", str(vault)).returncode == 0
    r = run_cli("pay", "electric", "--date", "2027-02-20", "--vault", str(vault))
    assert r.returncode == 0, r.stderr
    assert "goal_date: 2027-03-31\n" in p.read_text()


@requires_hledger
def test_pay_late_then_on_time_allowed(vault):
    p = write_bill(vault, due_day=31, goal="2027-01-31")
    assert run_cli("pay", "electric", "--date", "2027-02-05", "--vault", str(vault)).returncode == 0
    assert "goal_date: 2027-02-28\n" in p.read_text()
    r = run_cli("pay", "electric", "--date", "2027-02-20", "--vault", str(vault))
    assert r.returncode == 0, r.stderr


@requires_hledger
def test_pay_once_bill_becomes_done(vault):
    p = write_bill(vault, recurrence="once", due_day=None, goal="2026-11-15")
    r = run_cli("pay", "electric", "--date", "2026-11-10", "--vault", str(vault))
    assert r.returncode == 0, r.stderr
    text = p.read_text()
    assert "status: done\n" in text and "last_paid: 2026-11-10\n" in text
    r = run_cli("pay", "electric", "--date", "2026-11-11", "--vault", str(vault))
    assert r.returncode != 0 and "already paid" in r.stderr


@requires_hledger
def test_pay_rejects_bad_payer_and_leaves_files(vault):
    p = write_bill(vault)
    before = p.read_text()
    r = run_cli("pay", "electric", "--from", "mallory", "--vault", str(vault))
    assert r.returncode != 0
    assert p.read_text() == before


def test_mark_paid_appends_missing_keys(vault):
    p = write_bill(vault)
    p.write_text(p.read_text().replace("last_paid: \n", ""))
    bill = load_bills(vault)[0]
    mark_paid(bill, date(2026, 11, 10))
    text = p.read_text()
    assert text.count("last_paid: 2026-11-10\n") == 1
    assert text.index("last_paid") < text.index("\n---\n", 5)
    assert text.endswith(BODY)


@requires_hledger
def test_note_write_failure_names_both_files(vault):
    if os.geteuid() == 0:
        pytest.skip("root ignores directory permissions")
    write_bill(vault)
    j = vault / "Ledger" / "house.journal"
    os.chmod(vault / "Bills", 0o500)
    try:
        r = run_cli("pay", "electric", "--date", "2026-11-10", "--vault", str(vault))
    finally:
        os.chmod(vault / "Bills", 0o700)
    assert r.returncode != 0
    assert "house.journal" in r.stderr and "electric.md" in r.stderr
    assert balance(j, "expenses:house:utilities") == Decimal("120.50")


@requires_hledger
def test_done_bill_refused_without_again(vault):
    write_bill(vault, recurrence="once", due_day=None, goal="2026-11-15")
    p = vault / "Bills" / "electric.md"
    p.write_text(p.read_text().replace("status: queued", "status: done"))
    r = run_cli("pay", "electric", "--date", "2026-11-10", "--vault", str(vault))
    assert r.returncode != 0 and "already paid" in r.stderr
    r = run_cli("pay", "electric", "--date", "2026-11-10", "--again", "--vault", str(vault))
    assert r.returncode == 0, r.stderr


def test_load_bills_skips_dotfiles(vault):
    p = write_bill(vault)
    (vault / "Bills" / ".bill-abc.md").write_text(p.read_text())
    assert [b.path.name for b in load_bills(vault)] == ["electric.md"]


# --- final-review fix wave -------------------------------------------------

@requires_hledger
def test_late_double_tap_refused(vault):
    # Critical #1: a late payment advances goal_date; the same-day second tap used to pass R5.
    p = write_bill(vault, due_day=1, goal="2026-12-01")
    j = vault / "Ledger" / "house.journal"
    assert run_cli("pay", "electric", "--date", "2026-12-03", "--vault", str(vault)).returncode == 0
    assert "goal_date: 2027-01-01\n" in p.read_text()
    r = run_cli("pay", "electric", "--date", "2026-12-03", "--vault", str(vault))
    assert r.returncode != 0 and "already paid" in r.stderr
    assert balance(j, "expenses:house:utilities") == Decimal("120.50")
    assert "goal_date: 2027-01-01\n" in p.read_text()


@requires_hledger
def test_again_records_extra_charge_without_advancing(vault):
    # R10: --again is an extra charge, not a new cycle.
    p = write_bill(vault, due_day=1, goal="2026-12-01")
    j = vault / "Ledger" / "house.journal"
    assert run_cli("pay", "electric", "--date", "2026-12-03", "--vault", str(vault)).returncode == 0
    r = run_cli("pay", "electric", "--date", "2026-12-04", "--again", "--vault", str(vault))
    assert r.returncode == 0, r.stderr
    text = p.read_text()
    assert "goal_date: 2027-01-01\n" in text and "last_paid: 2026-12-04\n" in text
    assert balance(j, "expenses:house:utilities") == Decimal("241.00")


@pytest.mark.parametrize("recurrence,due_day,goal,gap,refused", [
    ("weekly", None, date(2026, 12, 1), 2, True),
    ("weekly", None, date(2026, 12, 1), 3, False),
    ("biweekly", None, date(2026, 12, 1), 6, True),
    ("biweekly", None, date(2026, 12, 1), 7, False),
    ("quarterly", 1, date(2027, 3, 1), 6, True),
    ("yearly", 1, date(2027, 12, 1), 7, False),
])
def test_already_paid_guard_window(recurrence, due_day, goal, gap, refused):
    from datetime import timedelta
    from household.bills import already_paid
    b = mk(recurrence, due_day, goal)
    b.last_paid = date(2026, 12, 3)
    assert already_paid(b, b.last_paid + timedelta(days=gap)) is refused


@pytest.mark.parametrize("status", ["Queued", "paused", "DONE"])
def test_unknown_status_refused_naming_file(vault, status):
    p = write_bill(vault)
    p.write_text(p.read_text().replace("status: queued", f"status: {status}"))
    with pytest.raises(BillError, match="electric.md"):
        load_bills(vault)


@pytest.mark.parametrize("status", ["queued", "done", "cancelled"])
def test_known_status_accepted(vault, status):
    p = write_bill(vault)
    p.write_text(p.read_text().replace("status: queued", f"status: {status}"))
    assert load_bills(vault)[0].status == status


@pytest.mark.parametrize("title", ["Reconciled with bank", "reconciled WITH bank"])
def test_bill_title_cannot_be_reconcile_marker(vault, title):
    write_bill(vault, title=title)
    with pytest.raises(BillError, match="electric.md"):
        load_bills(vault)
