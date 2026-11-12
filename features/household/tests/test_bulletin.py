import re
from datetime import date
from decimal import Decimal

from household.__main__ import main
from household.bulletin import render_bulletin
from household.journal import Posting, Transaction, append_transactions
from household.reconcile import reconcile
from tests.conftest import requires_hledger

SHARED = "assets:shared-checking"
TODAY = date(2026, 11, 12)


def _bill(vault, stem, title, goal, amount="50.00", recurrence="monthly", paid_from="shared"):
    (vault / "Bills" / f"{stem}.md").write_text(
        f"---\ntitle: {title}\npayee: Acme\namount: {amount}\ncategory: utilities\n"
        f"recurrence: {recurrence}\ndue_day: {goal.day}\ngoal_date: {goal.isoformat()}\n"
        f"paid_from: {paid_from}\nstatus: queued\n---\nbody\n")


def _seed(vault):
    j = vault / "Ledger" / "house.journal"
    append_transactions(j, [
        Transaction(date(2026, 10, 1), "Opening balance",
                    [Posting(SHARED, Decimal("1000.00")), Posting("equity:opening")]),
        Transaction(date(2026, 10, 5), "Electric",
                    [Posting("expenses:house:utilities", Decimal("80.00")), Posting(SHARED)],
                    comment="bill:power"),
        Transaction(date(2026, 10, 6), "Water",
                    [Posting("expenses:house:utilities", Decimal("1234.50")),
                     Posting("equity:members:bob")], comment="bill:water"),
    ])
    return j


@requires_hledger
def test_bulletin_lists_due_window(vault):
    _seed(vault)
    _bill(vault, "a", "Alpha", TODAY)
    _bill(vault, "b", "Beta", date(2026, 11, 26))
    _bill(vault, "c", "Gamma", date(2026, 11, 27))
    out = render_bulletin(vault, TODAY)
    assert out.splitlines()[0] == "House bulletin — Thursday, November 12"
    assert "Nov 12 · Alpha · $50.00" in out
    assert "Nov 26 · Beta · $50.00" in out
    assert "Gamma" not in out
    assert out.index("Alpha") < out.index("Beta")
    assert "Bills in the next 14 days:" in out


@requires_hledger
def test_bulletin_no_bills_due(vault):
    _seed(vault)
    assert "No bills due." in render_bulletin(vault, TODAY)


@requires_hledger
def test_bulletin_shows_mismatch_flag(vault):
    _seed(vault)
    reconcile(vault, Decimal("900"), date(2026, 11, 1))
    out = render_bulletin(vault, TODAY)
    assert "⚠️ Bank and ledger disagree by $20.00 since 2026-11-01" in out
    assert "last reconciled" not in out


@requires_hledger
def test_bulletin_unreconciled_label(vault):
    _seed(vault)
    out = render_bulletin(vault, TODAY)
    assert "Shared account: $920.00 (not yet reconciled)" in out
    assert "⚠️" not in out


@requires_hledger
def test_bulletin_reconciled_label(vault):
    _seed(vault)
    reconcile(vault, Decimal("920"), date(2026, 11, 1))
    assert "(last reconciled 2026-11-01)" in render_bulletin(vault, TODAY)


@requires_hledger
def test_covered_lines(vault):
    _seed(vault)
    out = render_bulletin(vault, TODAY)
    assert "Electric · $80.00 · paid by shared account" in out
    assert "Water · $1,234.50 · paid by bob" in out


@requires_hledger
def test_preview_does_not_record(vault, capsys):
    _seed(vault)
    args = ["bulletin", "--vault", str(vault), "--date", "2026-11-12"]
    assert main(args) == 0
    first = capsys.readouterr().out
    assert main(args) == 0
    assert capsys.readouterr().out == first
    assert "Electric" in first
    assert not (vault / "Ledger" / "bulletins.log").exists()
    assert main(args + ["--posted"]) == 0
    capsys.readouterr()
    assert (vault / "Ledger" / "bulletins.log").read_text() == "2026-11-12\n"
    assert main(args) == 0
    after = capsys.readouterr().out
    assert "Electric" not in after and "Water" not in after
    assert "Covered since last bulletin:" in after


@requires_hledger
def test_covered_only_after_last_posted(vault):
    _seed(vault)
    (vault / "Ledger" / "bulletins.log").write_text("2026-10-05\n\n")
    out = render_bulletin(vault, TODAY)
    assert "Water" in out and "Electric" not in out


@requires_hledger
def test_bulletin_never_reports_shortfall(vault):
    j = _seed(vault)
    append_transactions(j, [Transaction(date(2026, 10, 7), "Contribution from alice",
                                        [Posting(SHARED, Decimal("200.00")),
                                         Posting("equity:members:alice")])])
    _bill(vault, "a", "Alpha", TODAY)
    out = render_bulletin(vault, TODAY)
    low = out.lower()
    for word in ("owe", "behind", "short", "hasn't", "has not", "didn't", "missing"):
        assert word not in low, word
    for name in ("alice", "bob", "carol"):
        for m in re.finditer(name, low):
            assert low[:m.start()].endswith("paid by "), (name, out)
