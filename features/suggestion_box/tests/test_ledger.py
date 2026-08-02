from pathlib import Path
from features.suggestion_box.ledger import TouchLedger
from features.suggestion_box.models import TurnEvent, Touch


def ev(agent, touches):
    return TurnEvent(agent=agent, session_id="s1", operator="jared", ts="t",
                     role="assistant", text="x", touches=touches)


def test_record_survives_reopen(tmp_path: Path):
    """Durability IS the behaviour — the audit half is worthless if the ledger
    dies with the process."""
    p = tmp_path / "touches.jsonl"
    TouchLedger(p).record(ev("claude", [Touch("a.md", "injected")]))
    reopened = TouchLedger(p)
    assert reopened.touches_for("a.md") == {"claude": {"injected"}}


def test_kinds_compose_per_agent(tmp_path: Path):
    """Spec §4.2: icons compose. Claude injected-only vs Ariel tool+cited is
    the comparative signal the panel exists to show."""
    p = tmp_path / "t.jsonl"
    l = TouchLedger(p)
    l.record(ev("claude", [Touch("m.md", "injected")]))
    l.record(ev("ariel", [Touch("m.md", "tool"), Touch("m.md", "cited")]))
    assert l.touches_for("m.md") == {"claude": {"injected"}, "ariel": {"tool", "cited"}}


def test_duplicate_touches_deduped(tmp_path: Path):
    """Spec §4.2: the ledger records THAT a kind occurred, not how many times."""
    p = tmp_path / "t.jsonl"
    l = TouchLedger(p)
    for _ in range(3):
        l.record(ev("claude", [Touch("a.md", "tool")]))
    assert l.touches_for("a.md") == {"claude": {"tool"}}


def test_untouched_path_returns_empty(tmp_path: Path):
    """A blank result must be distinguishable and must not raise —
    'relevant but never touched' is a finding, not an error."""
    assert TouchLedger(tmp_path / "t.jsonl").touches_for("never.md") == {}


def test_records_paths_that_never_rank(tmp_path: Path):
    """Spec §4.2: a memory injected and ignored may never surface in the feed;
    that combination is exactly what must still be recorded."""
    p = tmp_path / "t.jsonl"
    l = TouchLedger(p)
    l.record(ev("claude", [Touch("System/Memory/never_ranked.md", "injected")]))
    assert "System/Memory/never_ranked.md" in l.all_paths()
