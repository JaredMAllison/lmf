from pathlib import Path

from features.suggestion_box.config import Config
from features.suggestion_box.display import DisplayState


def cfg(tmp, **kw):
    base = dict(vault_path=tmp, loom_url="", ledger_path=tmp / "l.jsonl",
                window_n=8, lam=0.7, mu=0.5, assistant_weight=0.3, k=3.0,
                threshold=1.0, port=0)
    base.update(kw)
    return Config(**base)


def test_score_decays_when_a_file_stops_ranking(tmp_path):
    d = DisplayState(cfg(tmp_path))
    d.update({"a.md": 10.0})
    d.update({})  # a.md no longer ranks
    assert dict(d.ordered())["a.md"] == 5.0  # 10 * mu


def test_file_drops_off_below_threshold(tmp_path):
    d = DisplayState(cfg(tmp_path, threshold=3.0))
    d.update({"a.md": 10.0})
    for _ in range(3):
        d.update({})          # 5.0 -> 2.5 -> 1.25
    assert "a.md" not in dict(d.ordered())


def test_ranking_again_refreshes_the_score(tmp_path):
    d = DisplayState(cfg(tmp_path))
    d.update({"a.md": 10.0})
    d.update({})
    d.update({"a.md": 8.0})
    assert dict(d.ordered())["a.md"] == 8.0


def test_existing_entries_never_move_upward(tmp_path):
    """Spec §6.2: entries drift DOWN only. If a long-present file could jump
    back to the top on a score bump, the list re-sorts and stability is lost."""
    d = DisplayState(cfg(tmp_path))
    d.update({"old.md": 10.0})
    d.update({"new.md": 10.0})
    order_before = [p for p, _ in d.ordered()]
    assert order_before.index("new.md") < order_before.index("old.md")
    d.update({"old.md": 99.0})  # huge bump on the older entry
    order_after = [p for p, _ in d.ordered()]
    assert order_after.index("new.md") < order_after.index("old.md")


def test_new_entries_enter_at_the_top(tmp_path):
    d = DisplayState(cfg(tmp_path))
    d.update({"first.md": 5.0})
    d.update({"second.md": 5.0})
    assert [p for p, _ in d.ordered()][0] == "second.md"
