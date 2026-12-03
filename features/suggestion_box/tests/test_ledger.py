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
    """Spec §4.2: the ledger records THAT a kind occurred, not how many times.
    Verifies both in-memory dedup AND disk durability — the set masks disk regressions."""
    p = tmp_path / "t.jsonl"
    l = TouchLedger(p)
    for _ in range(3):
        l.record(ev("claude", [Touch("a.md", "tool")]))
    assert l.touches_for("a.md") == {"claude": {"tool"}}
    # Verify only one line written to disk (in-memory set alone doesn't guarantee this)
    disk_lines = [line for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(disk_lines) == 1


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


def test_torn_line_recovery(tmp_path: Path):
    """_load() must skip malformed JSON lines without poisoning the whole ledger.
    A torn final line from an interrupted write must not crash — the good records
    must survive."""
    p = tmp_path / "t.jsonl"
    # Write one valid record + one deliberately truncated line directly to disk
    valid_record = '{"agent": "claude", "path": "good.md", "kind": "tool", "session_id": "s1", "operator": "jared", "ts": "t"}'
    torn_line = '{"agent": "claude", "path": "bad.md", "kind": "injected"'  # incomplete JSON
    p.write_text(valid_record + "\n" + torn_line, encoding="utf-8")

    # Load the ledger — should not raise despite the malformed line
    ledger = TouchLedger(p)

    # Good record must be loaded
    assert ledger.touches_for("good.md") == {"claude": {"tool"}}
    # Torn record must be silently skipped
    assert ledger.touches_for("bad.md") == {}
    # all_paths should only contain the good one
    assert ledger.all_paths() == {"good.md"}
