import math
from pathlib import Path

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
