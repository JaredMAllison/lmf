from datetime import date
from decimal import Decimal

from household.__main__ import main
from household.journal import Posting, Transaction, append_transactions
from household.reconcile import last_reconciled, open_mismatches, reconcile
from tests.conftest import requires_hledger

SHARED = "assets:shared-checking"


def _setup(vault):
    j = vault / "Ledger" / "house.journal"
    append_transactions(j, [
        Transaction(date(2026, 1, 1), "Opening balance",
                    [Posting(SHARED, Decimal("500.00")), Posting("equity:opening")]),
        Transaction(date(2026, 1, 10), "Power",
                    [Posting("expenses:house:utilities", Decimal("100.00")), Posting(SHARED)]),
    ])
    return j


@requires_hledger
def test_reconcile_match_writes_assertion(vault):
    from household.journal import run_hledger
    j = _setup(vault)
    r = reconcile(vault, Decimal("400"), date(2026, 1, 31))
    assert r.matched and r.computed == Decimal("400.00")
    assert "= $400.00" in j.read_text()
    run_hledger(j, "check", "accounts", "commodities")


@requires_hledger
def test_reconcile_mismatch_flags_not_corrects(vault):
    j = _setup(vault)
    before = j.read_bytes()
    r = reconcile(vault, Decimal("390"), date(2026, 1, 31))
    assert not r.matched and r.computed == Decimal("400.00")
    assert j.read_bytes() == before
    assert open_mismatches(vault) == ["- [ ] 2026-01-31 stated $390.00, ledger $400.00, difference -$10.00"]


@requires_hledger
def test_mismatch_difference_is_stated_minus_ledger(vault):
    _setup(vault)
    reconcile(vault, Decimal("1410.50"), date(2026, 1, 31))
    assert open_mismatches(vault) == ["- [ ] 2026-01-31 stated $1,410.50, ledger $400.00, difference $1,010.50"]


@requires_hledger
def test_later_match_resolves_open_mismatches(vault):
    _setup(vault)
    reconcile(vault, Decimal("390"), date(2026, 1, 31))
    reconcile(vault, Decimal("400"), date(2026, 2, 1))
    assert open_mismatches(vault) == []
    text = (vault / "Ledger" / "mismatches.md").read_text()
    assert "- [x] 2026-01-31 stated $390.00, ledger $400.00, difference -$10.00 resolved 2026-02-01" in text
    assert text.startswith("# Reconciliation mismatches")


@requires_hledger
def test_last_reconciled_none_then_date(vault):
    _setup(vault)
    assert last_reconciled(vault) is None
    reconcile(vault, Decimal("400"), date(2026, 1, 31))
    reconcile(vault, Decimal("400"), date(2026, 2, 5))
    assert last_reconciled(vault) == date(2026, 2, 5)


@requires_hledger
def test_cli_reconcile_exits_zero_on_both(vault, capsys):
    _setup(vault)
    assert main(["reconcile", "--vault", str(vault), "--balance", "390", "--date", "2026-01-31"]) == 0
    assert "not matched" in capsys.readouterr().out.lower()
    assert main(["reconcile", "--vault", str(vault), "--balance", "$400", "--date", "2026-01-31"]) == 0
    assert "matched" in capsys.readouterr().out.lower()
