from datetime import date
from decimal import Decimal

import pytest

from household.journal import JournalError, Posting, Transaction, append_transactions, balance
from tests.conftest import requires_hledger


def _journal(vault):
    return vault / "Ledger" / "house.journal"


@requires_hledger
def test_append_then_balance(vault):
    j = _journal(vault)
    t = Transaction(date(2026, 1, 5), "Contribution", [
        Posting("assets:shared-checking", Decimal("100.00")),
        Posting("equity:members:alice", None),
    ])
    append_transactions(j, [t])
    assert balance(j, "assets:shared-checking") == Decimal("100.00")
    assert balance(j, "assets:shared-checking", as_of=date(2026, 1, 4)) == Decimal("0")
    assert balance(j, "assets:shared-checking", as_of=date(2026, 1, 5)) == Decimal("100.00")


@requires_hledger
def test_failed_check_leaves_journal_untouched(vault):
    j = _journal(vault)
    before = j.read_bytes()
    bad = Transaction(date(2026, 1, 5), "Unbalanced", [
        Posting("assets:shared-checking", Decimal("100.00")),
        Posting("equity:members:alice", Decimal("-50.00")),
    ])
    with pytest.raises(JournalError):
        append_transactions(j, [bad])
    assert j.read_bytes() == before
    assert [p.name for p in j.parent.iterdir() if p.name != "mismatches.md"] == ["house.journal"]


@requires_hledger
def test_undeclared_account_refused(vault):
    j = _journal(vault)
    before = j.read_bytes()
    bad = Transaction(date(2026, 1, 5), "x", [
        Posting("assets:shared-checking", Decimal("1.00")),
        Posting("equity:members:mallory", None),
    ])
    with pytest.raises(JournalError):
        append_transactions(j, [bad])
    assert j.read_bytes() == before


@requires_hledger
def test_amount_renders_with_thousands(vault):
    j = _journal(vault)
    t = Transaction(date(2026, 1, 5), "Big", [
        Posting("assets:shared-checking", Decimal("1234.56")),
        Posting("equity:members:alice", None),
    ], comment="note")
    append_transactions(j, [t])
    text = j.read_text()
    assert "$1,234.56" in text and "; note" in text


@requires_hledger
def test_render_rejects_account_with_newline(vault):
    j = _journal(vault)
    before = j.read_bytes()
    bad = Transaction(date(2026, 1, 5), "x", [
        Posting("assets:shared-checking", Decimal("1.00")),
        Posting("equity:members:bob\n", None),
    ])
    with pytest.raises(JournalError):
        append_transactions(j, [bad])
    assert j.read_bytes() == before
    with pytest.raises(JournalError):
        balance(j, "assets:shared-checking\n")


@requires_hledger
def test_check_failure_names_real_journal_not_temp(vault):
    j = _journal(vault)
    bad = Transaction(date(2026, 1, 5), "x", [
        Posting("assets:shared-checking", Decimal("1.00")),
        Posting("equity:members:mallory", None),
    ])
    with pytest.raises(JournalError) as ei:
        append_transactions(j, [bad])
    assert ".house-" not in str(ei.value)
    assert str(j) in str(ei.value)


@requires_hledger
def test_append_fsyncs_temp_before_replace(vault, monkeypatch):
    # Spy, not mock: the real fsync and replace still run; we only record the order.
    import os
    calls = []
    real_fsync, real_replace = os.fsync, os.replace
    monkeypatch.setattr(os, "fsync", lambda fd: (calls.append("fsync"), real_fsync(fd))[1])
    monkeypatch.setattr(os, "replace", lambda a, b: (calls.append("replace"), real_replace(a, b))[1])
    append_transactions(_journal(vault), [Transaction(date(2026, 1, 1), "Opening balance", [
        Posting("assets:shared-checking", Decimal("1.00")), Posting("equity:opening")])])
    assert calls[:2] == ["fsync", "replace"]
