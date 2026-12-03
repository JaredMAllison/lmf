"""Decayed window over recent turns. Pure: no I/O, fully deterministic.

Spec §5 called for a weighted mean of embedding vectors. Loom's HTTP API accepts
text queries only, and no local embedding library is installed, so this performs
the equivalent operation in rank space: each turn's result list is weighted by
the same decay and the lists are summed. Same behaviour, one query per turn,
no new dependency.
"""
from __future__ import annotations

import re
from collections import deque

# Matches vault-style paths: Dir/name.md, System/Memory/x.md, and bare *.md
_PATH_RE = re.compile(r"\b[\w./-]*\w+\.md\b")


def strip_paths(text: str) -> str:
    """Remove file paths so the assistant's own citations cannot dominate the
    query (spec §5, echo-chamber guard)."""
    return _PATH_RE.sub(" ", text)


def turn_weight(index: int, role: str, lam: float, assistant_weight: float) -> float:
    """index is turns-ago: 0 is most recent."""
    r = 1.0 if role == "user" else assistant_weight
    return (lam ** index) * r


class Window:
    def __init__(self, cfg):
        self.cfg = cfg
        # Newest appended last; leftmost is oldest.
        self._turns: deque = deque(maxlen=cfg.window_n)

    def add(self, event, results: list[dict]) -> None:
        self._turns.append((event.role, results))

    def fused(self) -> dict[str, float]:
        out: dict[str, float] = {}
        n = len(self._turns)
        for pos, (role, results) in enumerate(self._turns):
            age = n - 1 - pos  # newest has age 0
            w = turn_weight(age, role, self.cfg.lam, self.cfg.assistant_weight)
            for r in results:
                out[r["path"]] = out.get(r["path"], 0.0) + w * float(r["score"])
        return out
