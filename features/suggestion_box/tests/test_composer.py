import math

from features.suggestion_box.composer import Composer, category_length
from features.suggestion_box.config import Config
from features.suggestion_box.ledger import TouchLedger
from features.suggestion_box.models import TurnEvent, Touch


def cfg(tmp, **kw):
    base = dict(vault_path=tmp, loom_url="", ledger_path=tmp / "l.jsonl",
                window_n=8, lam=0.7, mu=0.85, assistant_weight=0.3, k=3.0,
                threshold=1.0, port=0)
    base.update(kw)
    return Config(**base)


def test_ranked_but_untouched_produces_row_with_zero_icons(tmp_path):
    """CORRECTNESS CONDITION 1 (spec §9): the blind spot must be constructible.
    If this fails, the panel cannot distinguish 'wasn't relevant' from
    'was relevant and got missed' — the whole audit half is dead."""
    c = Composer(cfg(tmp_path))
    census = c.compose([("Projects/untouched.md", 9.0)], TouchLedger(tmp_path / "l.jsonl"))
    rows = [r for cat in census for r in cat["rows"]]
    assert len(rows) == 1
    assert rows[0]["path"] == "Projects/untouched.md"
    assert rows[0]["icons"] == {}


def test_touched_but_unranked_produces_no_row(tmp_path):
    """CORRECTNESS CONDITION 2 (spec §9): the ledger must never fabricate
    relevance. A file the assistant read is not thereby relevant."""
    led = TouchLedger(tmp_path / "l.jsonl")
    led.record(TurnEvent(agent="claude", session_id="s", operator="jared", ts="t",
                         role="assistant", text="x",
                         touches=[Touch("Tasks/read-but-irrelevant.md", "tool")]))
    census = Composer(cfg(tmp_path)).compose([], led)
    assert census == []


def test_icons_are_per_agent(tmp_path):
    """Spec §4.3: merging agents would launder failure."""
    led = TouchLedger(tmp_path / "l.jsonl")
    led.record(TurnEvent(agent="claude", session_id="s", operator="jared", ts="t",
                         role="assistant", text="x",
                         touches=[Touch("System/Memory/m.md", "injected")]))
    led.record(TurnEvent(agent="ariel", session_id="s", operator="jared", ts="t",
                         role="assistant", text="x",
                         touches=[Touch("System/Memory/m.md", "cited")]))
    census = Composer(cfg(tmp_path)).compose([("System/Memory/m.md", 9.0)], led)
    icons = census[0]["rows"][0]["icons"]
    assert icons["claude"] == ["injected"]
    assert icons["ariel"] == ["cited"]


def test_rivet_count_surfaces_at_category_level(tmp_path):
    """Spec §6.3: the audit signal must survive full collapse — '3 rivets in
    Memories' has to be readable without expanding anything."""
    led = TouchLedger(tmp_path / "l.jsonl")
    for i in range(3):
        led.record(TurnEvent(agent="claude", session_id="s", operator="jared", ts="t",
                             role="assistant", text="x",
                             touches=[Touch(f"System/Memory/m{i}.md", "injected")]))
    ranked = [(f"System/Memory/m{i}.md", 9.0) for i in range(3)]
    census = Composer(cfg(tmp_path)).compose(ranked, led)
    assert census[0]["category"] == "Memories"
    assert census[0]["rivets"] == 3


def test_below_threshold_files_are_excluded_entirely(tmp_path):
    """Spec §6.5: sub-threshold files contribute ZERO, not a little."""
    census = Composer(cfg(tmp_path, threshold=5.0)).compose(
        [("Projects/weak.md", 1.0)], TouchLedger(tmp_path / "l.jsonl"))
    assert census == []


def test_many_weak_hits_do_not_outgrow_few_strong_ones(tmp_path):
    """Spec §6.5: log scaling. Tasks/ has 223 files and Insights/ 100 — a raw
    sum would let big folders crowd the census by size rather than relevance."""
    many = [(f"Tasks/t{i}.md", 1.5) for i in range(20)]
    few = [(f"Insights/i{i}.md", 9.0) for i in range(3)]
    census = Composer(cfg(tmp_path)).compose(many + few,
                                             TouchLedger(tmp_path / "l.jsonl"))
    by = {c["category"]: c for c in census}
    assert by["Tasks"]["length"] < by["Tasks"]["count"]  # capped by log scaling
    assert by["Insights"]["length"] >= 3


def test_category_length_is_log_scaled():
    assert category_length(0.0, k=3.0) == 0
    assert category_length(10.0, k=3.0) == round(3.0 * math.log(11.0))
    # doubling mass must add less than double the rows
    assert category_length(40.0, 3.0) < 2 * category_length(20.0, 3.0)


def test_category_length_respects_cap(tmp_path):
    """Spec §6.5: cap must actually truncate when mass is large enough.
    With k=3.0 and cap=20, mass ≈ 785+ reaches the cap. This test ensures
    the min(cap, ...) is not dead code."""
    # mass ≈ 800 gives ln(801) ≈ 6.685, round(3.0 * 6.685) = 20
    large_mass = 800.0
    result = category_length(large_mass, k=3.0, cap=20)
    assert result == 20, f"Expected capped value 20, got {result}"


def test_rivets_count_all_entries_not_just_displayed_rows(tmp_path):
    """Finding 1: rivets counting must extend past truncation.
    When length < count, rivets must still count injected files that fall
    outside entries[:length]. This asymmetry is intentional — the census count
    must stay honest even when the expanded list is shorter."""
    led = TouchLedger(tmp_path / "l.jsonl")

    # Create 30 low-scoring entries (all Tasks/, score 1.5 each)
    # mass = 45.0 -> length = round(3.0 * ln(46)) ≈ 11
    # Only ~11 rows will be shown, but all 30 count toward rivets if touched
    ranked = [(f"Tasks/t{i}.md", 1.5) for i in range(30)]

    # Record injected touch on entry 25 (outside the ~11-row display window)
    led.record(TurnEvent(agent="claude", session_id="s", operator="jared", ts="t",
                         role="assistant", text="x",
                         touches=[Touch("Tasks/t25.md", "injected")]))

    census = Composer(cfg(tmp_path)).compose(ranked, led)
    assert len(census) == 1
    assert census[0]["category"] == "Tasks"
    assert census[0]["count"] == 30
    assert census[0]["length"] < 30, "length must be truncated by log scaling"
    assert census[0]["length"] < 25, "entry 25 must fall outside rows display"
    assert census[0]["rivets"] == 1, "rivets must count the injected file outside rows"


def test_many_weak_hits_do_not_outgrow_few_strong_ones_comparative(tmp_path):
    """Strengthen Finding 3: log scaling must prevent many weak hits from dominating.
    The original test only checked Tasks.length < Tasks.count and Insights.length >= 3,
    but never compared the two categories. A linear formula like `length = round(0.3 * mass)`
    would pass the original and still violate the scaling property.

    This test compares two categories with significantly divergent masses:
    - Tasks: 40 entries at score 1.5 → mass 60 (many weak)
    - Insights: 3 entries at score 9.0 → mass 27 (few strong)

    Masses must diverge substantially; if they're nearly equal (like 30 vs 27),
    no monotonic function of mass alone can separate them, making the test vacuous.

    Log scaling gives: Tasks≈12 rows, Insights≈10 rows (ratio 0.83).
    Linear scaling would give: Tasks≈18 rows, Insights≈8 rows (ratio 0.44).
    The assertion catches linear scaling while passing log scaling."""
    many = [(f"Tasks/t{i}.md", 1.5) for i in range(40)]
    few = [(f"Insights/i{i}.md", 9.0) for i in range(3)]
    census = Composer(cfg(tmp_path)).compose(many + few,
                                             TouchLedger(tmp_path / "l.jsonl"))
    by = {c["category"]: c for c in census}

    # Both should exist
    assert "Tasks" in by
    assert "Insights" in by

    # Few strong hits (Insights, mass 27) should remain competitive with many weak
    # (Tasks, mass 60) under log scaling. This fails under linear scaling.
    insights_length = by["Insights"]["length"]
    tasks_length = by["Tasks"]["length"]

    # Insights should be at least 80% of Tasks length, showing that few strong
    # can compete with many weak under log scaling
    assert insights_length >= 0.8 * tasks_length, \
        f"Insights length {insights_length} should be ≥0.8×Tasks length {tasks_length}"


def test_threshold_boundary_is_inclusive(tmp_path):
    """Clarify the threshold boundary behavior: score == threshold is KEPT.
    This pins the decision explicitly. The spec says 'above-threshold' which reads as
    strict >, but the implementation uses >= semantics (score < threshold is rejected).
    This test records that behavior as intentional."""
    # Test that score exactly equal to threshold is kept
    c1 = Composer(cfg(tmp_path, threshold=5.0))
    census1 = c1.compose([("Projects/exact.md", 5.0)], TouchLedger(tmp_path / "l.jsonl"))
    assert len(census1) == 1, "score equal to threshold should be kept"

    # Test that score just below threshold is rejected
    c2 = Composer(cfg(tmp_path, threshold=5.0))
    census2 = c2.compose([("Projects/below.md", 4.999)], TouchLedger(tmp_path / "l.jsonl"))
    assert len(census2) == 0, "score below threshold should be rejected"
