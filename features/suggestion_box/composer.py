"""The join: ranking x ledger -> census.

Spec §3.1: this is the ONLY place relevance and touch meet. Both inputs are
computed independently, which is what makes 'ranked but never touched' a
computable set difference.

Not pure: a Composer remembers the order in which it first saw each category,
because the category list needs the same drift discipline as the rows (spec
§6.2). See compose() — this is the one piece of state here and it is only ever
appended to.
"""
from __future__ import annotations

import math

from features.suggestion_box.categorize import categorize


def category_length(mass: float, k: float, cap: int = 20) -> int:
    """Spec §6.5: length = clamp(round(k * ln(1 + mass)), 0, cap).

    Log-scaled so a category needs exponentially more accumulated relevance to
    earn each additional row; otherwise a large directory wins on volume.
    """
    if mass <= 0:
        return 0
    return max(0, min(cap, round(k * math.log(1.0 + mass))))


class Composer:
    def __init__(self, cfg):
        self.cfg = cfg
        # Category -> first-appearance sequence number. Never reassigned, so a
        # category that decays out and later returns reclaims its old slot
        # rather than jumping to the end. Bounded by the number of categories.
        self._cat_seq: dict[str, int] = {}
        self._next_cat_seq = 0

    def _sequence(self, cat: str) -> int:
        if cat not in self._cat_seq:
            self._cat_seq[cat] = self._next_cat_seq
            self._next_cat_seq += 1
        return self._cat_seq[cat]

    def compose(self, ranked: list[tuple[str, float]], ledger) -> list[dict]:
        buckets: dict[str, list[tuple[str, float]]] = {}
        for path, score in ranked:
            if score < self.cfg.threshold:
                continue  # sub-threshold contributes ZERO (spec §6.5)
            cat = categorize(path, self.cfg.vault_path)
            if cat not in buckets:
                self._sequence(cat)  # first appearance fixes this category's slot
            buckets.setdefault(cat, []).append((path, score))

        census = []
        for cat, entries in buckets.items():
            # Order is inherited from the caller (drift order, spec §6.2).
            # Do NOT sort by score here — that would re-sort the list every
            # refresh and destroy the stability the panel depends on.
            mass = sum(s for _, s in entries)
            length = category_length(mass, self.cfg.k)
            rows = []
            rivets = 0
            for path, score in entries[:length]:
                icons = {a: sorted(k) for a, k in ledger.touches_for(path).items()}
                rows.append({"path": path, "score": round(score, 3), "icons": icons})
            for path, _ in entries:
                if any("injected" in k for k in ledger.touches_for(path).values()):
                    rivets += 1
            census.append({
                "category": cat,
                "count": len(entries),
                "length": length,
                "rows": rows,
                "rivets": rivets,
            })
        # Same discipline as the rows above, applied to the category list: order
        # by first-appearance sequence, never by count. Sorting by count moves
        # header positions under the eye on every 2s refresh as counts shift,
        # which is precisely the instability §6.2 exists to prevent. A category
        # holds its slot once it appears; new categories append.
        census.sort(key=lambda c: self._cat_seq[c["category"]])
        return census
