from features.suggestion_box.config import Config
from features.suggestion_box.models import TurnEvent
from features.suggestion_box.window import Window, strip_paths, turn_weight
from pathlib import Path


def cfg(**kw):
    base = dict(vault_path=Path("/tmp"), loom_url="", ledger_path=Path("/tmp/l.jsonl"),
                window_n=8, lam=0.7, mu=0.85, assistant_weight=0.3, k=3.0,
                threshold=1.0, port=0)
    base.update(kw)
    return Config(**base)


def test_strip_paths_removes_filenames_keeps_prose():
    """Spec §5: the echo chamber operates through filenames the assistant just
    cited. Strip those, keep the vocabulary."""
    text = "I read Projects/lmf.md and System/Memory/feedback_x.md about rupture"
    out = strip_paths(text)
    assert "Projects/lmf.md" not in out
    assert "feedback_x.md" not in out
    assert "rupture" in out


def test_user_turn_outweighs_assistant_turn_at_same_age():
    """Spec §5: user intent dominates; assistant text is vocabulary only."""
    assert turn_weight(0, "user", 0.7, 0.3) > turn_weight(0, "assistant", 0.7, 0.3)


def test_weight_decays_with_age():
    assert turn_weight(0, "user", 0.7, 0.3) > turn_weight(3, "user", 0.7, 0.3)


def test_fusion_sums_weighted_scores_across_turns():
    """A path appearing in several recent turns must outrank one appearing
    once, even if that single appearance scored higher."""
    w = Window(cfg())
    ev = lambda r: TurnEvent(agent="claude", session_id="s", operator="jared",
                             ts="t", role=r, text="x", touches=[])
    # oldest first. b.md scores higher but appears once, and long ago;
    # a.md scores lower but appears in the two most recent turns.
    # a: 5.0 * (0.7^1 + 0.7^0) = 8.50
    # b: 9.0 * (0.7^2)         = 4.41
    w.add(ev("user"), [{"path": "b.md", "score": 9.0}])
    w.add(ev("user"), [{"path": "a.md", "score": 5.0}])
    w.add(ev("user"), [{"path": "a.md", "score": 5.0}])
    fused = w.fused()
    assert fused["a.md"] > fused["b.md"]


def test_window_evicts_beyond_n():
    """Only the last N turns may influence the query."""
    w = Window(cfg(window_n=2))
    ev = lambda t: TurnEvent(agent="claude", session_id="s", operator="jared",
                             ts="t", role="user", text=t, touches=[])
    w.add(ev("old"), [{"path": "old.md", "score": 10.0}])
    w.add(ev("mid"), [{"path": "mid.md", "score": 1.0}])
    w.add(ev("new"), [{"path": "new.md", "score": 1.0}])
    assert "old.md" not in w.fused()
