import threading
from pathlib import Path

import pytest

from features.suggestion_box.config import Config
from features.suggestion_box.daemon import Engine
from features.suggestion_box.ledger import TouchLedger
from features.suggestion_box.models import TurnEvent, Touch
from features.suggestion_box.retriever import LoomUnavailable


def cfg(tmp):
    return Config(vault_path=tmp, loom_url="", ledger_path=tmp / "l.jsonl",
                  window_n=8, lam=0.7, mu=0.85, assistant_weight=0.3, k=3.0,
                  threshold=1.0, port=0)


class StubRetriever:
    def __init__(self, results=None, fail=False):
        self.results, self.fail, self.calls = results or [], fail, []

    def search(self, query, limit=20):
        if self.fail:
            raise LoomUnavailable("down")
        self.calls.append(query)
        return self.results


def ev(role, text, touches=()):
    return TurnEvent(agent="claude", session_id="s", operator="jared", ts="t",
                     role=role, text=text, touches=list(touches))


def test_bind_defaults_to_loopback(monkeypatch):
    """C3: the panel renders vault paths derived from live conversation and the
    server has no auth. Binding 0.0.0.0 by default publishes that to every LAN
    device and to anything arriving over the network-wide WireGuard. Loopback is
    the default; exposure must be an explicit act."""
    monkeypatch.delenv("SB_BIND", raising=False)
    assert Config.from_env().bind == "127.0.0.1"


def test_bind_honours_env_override(monkeypatch):
    """The opt-in half: LAN access is still available, just deliberate."""
    monkeypatch.setenv("SB_BIND", "0.0.0.0")
    assert Config.from_env().bind == "0.0.0.0"


def test_ingest_records_touches_even_when_nothing_ranks(tmp_path):
    """Spec §4.1: the ledger is live at MVP, independent of retrieval."""
    led = TouchLedger(tmp_path / "l.jsonl")
    eng = Engine(cfg(tmp_path), StubRetriever([]), led)
    eng.ingest(ev("assistant", "x", [Touch("System/Memory/m.md", "injected")]))
    assert led.touches_for("System/Memory/m.md") == {"claude": {"injected"}}


def test_index_unavailable_is_reported_not_rendered_as_empty(tmp_path):
    """Spec §8, first row: an empty list and a broken index look identical.
    Empty must never render as calm."""
    eng = Engine(cfg(tmp_path), StubRetriever(fail=True), TouchLedger(tmp_path / "l.jsonl"))
    eng.ingest(ev("user", "cockpit"))
    assert eng.census()["status"] == "index_unavailable"


def test_empty_results_reported_as_index_empty(tmp_path):
    eng = Engine(cfg(tmp_path), StubRetriever([]), TouchLedger(tmp_path / "l.jsonl"))
    eng.ingest(ev("user", "cockpit"))
    assert eng.census()["status"] == "index_empty"


def test_ok_status_with_categories(tmp_path):
    r = StubRetriever([{"path": "Projects/a.md", "score": 9.0, "heading": "", "snippet": ""}])
    eng = Engine(cfg(tmp_path), r, TouchLedger(tmp_path / "l.jsonl"))
    eng.ingest(ev("user", "cockpit"))
    out = eng.census()
    assert out["status"] == "ok"
    assert out["categories"][0]["category"] == "Projects"


def test_assistant_turn_query_has_paths_stripped(tmp_path):
    """Spec §5: the assistant's own citations must not drive the query."""
    r = StubRetriever([])
    eng = Engine(cfg(tmp_path), r, TouchLedger(tmp_path / "l.jsonl"))
    eng.ingest(ev("assistant", "see Projects/lmf.md about rupture"))
    assert "Projects/lmf.md" not in r.calls[0]
    assert "rupture" in r.calls[0]


def test_each_turn_queried_once_only(tmp_path):
    """Older turns are cached, not re-queried — one new Loom call per turn."""
    r = StubRetriever([])
    eng = Engine(cfg(tmp_path), r, TouchLedger(tmp_path / "l.jsonl"))
    eng.ingest(ev("user", "one"))
    eng.ingest(ev("user", "two"))
    eng.census(); eng.census()
    assert len(r.calls) == 2


def test_stale_adapter_is_surfaced(tmp_path):
    """Spec §8: an adapter that breaks on a format change must be visible.
    Otherwise the feed quietly watches only one agent and looks healthy."""
    r = StubRetriever([{"path": "Projects/a.md", "score": 9.0, "heading": "", "snippet": ""}])
    eng = Engine(cfg(tmp_path), r, TouchLedger(tmp_path / "l.jsonl"))
    eng.ingest(ev("user", "cockpit"))
    eng.mark_adapter_stale("claude")
    assert eng.census()["stale_adapters"] == ["claude"]


def test_no_stale_adapters_by_default(tmp_path):
    eng = Engine(cfg(tmp_path), StubRetriever([]), TouchLedger(tmp_path / "l.jsonl"))
    assert eng.census()["stale_adapters"] == []


def test_stale_adapter_clears_on_successful_parse(tmp_path):
    """Regression guard: deleting the `discard` line in ingest() would go
    undetected by test_stale_adapter_is_surfaced alone, since that test only
    checks that marking surfaces the flag, never that it clears."""
    r = StubRetriever([])
    eng = Engine(cfg(tmp_path), r, TouchLedger(tmp_path / "l.jsonl"))
    eng.mark_adapter_stale("claude")
    eng.ingest(ev("user", "cockpit"))  # ev() always uses agent="claude"
    assert eng.census()["stale_adapters"] == []


def test_concurrent_ingest_and_census_do_not_raise(tmp_path):
    """Spec: Engine is shared across SSE-poll threads (census() every 2s) and
    (from Task 11) request threads calling ingest(). Without a lock, ingest()
    mutating window/display/self._stale while census() iterates them can raise
    RuntimeError: dictionary/set changed size during iteration. Bounded and
    deterministic: fixed iteration counts, joined threads, no sleep-based timing."""
    r = StubRetriever([{"path": "Projects/a.md", "score": 9.0, "heading": "", "snippet": ""}])
    eng = Engine(cfg(tmp_path), r, TouchLedger(tmp_path / "l.jsonl"))
    errors = []

    def hammer_census():
        for _ in range(500):
            try:
                eng.census()
            except Exception as exc:  # noqa: BLE001 - we want to catch and report ANY escape
                errors.append(exc)

    reader = threading.Thread(target=hammer_census)
    reader.start()
    for i in range(200):
        eng.ingest(ev("user", f"turn {i}", [Touch(f"Projects/f{i}.md", "cited")]))
    reader.join()

    assert errors == []
