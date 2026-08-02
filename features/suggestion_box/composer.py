"""The join: ranking x ledger -> census. Pure.

Spec §3.1: this is the ONLY place relevance and touch meet. Both inputs are
computed independently, which is what makes 'ranked but never touched' a
computable set difference.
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

    def compose(self, ranked: list[tuple[str, float]], ledger) -> list[dict]:
        buckets: dict[str, list[tuple[str, float]]] = {}
        for path, score in ranked:
            if score < self.cfg.threshold:
                continue  # sub-threshold contributes ZERO (spec §6.5)
            cat = categorize(path, self.cfg.vault_path)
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
        census.sort(key=lambda c: c["count"], reverse=True)
        return census
