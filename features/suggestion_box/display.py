"""Display state: mu decay plus drift ordering. Spec §6.2.

Ordering is by ENTRY SEQUENCE, not by score. New entries get the next (higher)
sequence number and therefore sit at the top; everything else only ever moves
down as newer items arrive. A score-sorted list would re-order every refresh,
which makes the panel demand attention rather than reward a glance.
"""
from __future__ import annotations


class DisplayState:
    def __init__(self, cfg):
        self.cfg = cfg
        self._scores: dict[str, float] = {}
        self._seq: dict[str, int] = {}
        self._next = 0

    def update(self, fused: dict[str, float]) -> None:
        # Decay everything currently on screen.
        for path in list(self._scores):
            self._scores[path] *= self.cfg.mu

        # Refresh anything that ranked this turn; assign sequence to newcomers.
        for path, score in fused.items():
            if path not in self._seq:
                self._seq[path] = self._next
                self._next += 1
            self._scores[path] = score

        # Evict below threshold.
        for path in [p for p, s in self._scores.items() if s < self.cfg.threshold]:
            del self._scores[path]
            del self._seq[path]

    def ordered(self) -> list[tuple[str, float]]:
        return [(p, self._scores[p])
                for p in sorted(self._scores, key=lambda p: self._seq[p], reverse=True)]
