"""Append-only touch ledger.

Knows nothing about relevance or ranking. Spec §3.1: if this module ever learns
what ranked, 'relevant but never touched' stops being computable.
"""
from __future__ import annotations

import json
from pathlib import Path


class TouchLedger:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # agent -> path -> set(kind)
        self._index: dict[str, dict[str, set[str]]] = {}
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            return
        with self.path.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    d = json.loads(line)
                except json.JSONDecodeError:
                    continue  # a torn final line must not poison the whole ledger
                self._remember(d["agent"], d["path"], d["kind"])

    def _remember(self, agent: str, path: str, kind: str) -> None:
        self._index.setdefault(agent, {}).setdefault(path, set()).add(kind)

    def record(self, event) -> None:
        new = []
        for t in event.touches:
            known = self._index.get(event.agent, {}).get(t.path, set())
            if t.kind in known:
                continue  # dedupe: record THAT, not how many times
            self._remember(event.agent, t.path, t.kind)
            new.append({
                "agent": event.agent, "path": t.path, "kind": t.kind,
                "session_id": event.session_id, "operator": event.operator,
                "ts": event.ts,
            })
        if not new:
            return
        with self.path.open("a", encoding="utf-8") as fh:
            for rec in new:
                fh.write(json.dumps(rec, sort_keys=True) + "\n")
            fh.flush()

    def touches_for(self, path: str) -> dict[str, set[str]]:
        out = {}
        for agent, paths in self._index.items():
            if path in paths:
                out[agent] = set(paths[path])
        return out

    def all_paths(self) -> set[str]:
        return {p for paths in self._index.values() for p in paths}
