"""Fixed-width report table and exit-code rule. Pure formatting, no I/O."""
from __future__ import annotations

from features.floor_setup.core import Result


def render(results: list[Result]) -> str:
    rows = [("piece", "state", "why")] + [(r.piece, r.state, r.why) for r in results]
    w0 = max(len(r[0]) for r in rows)
    w1 = max(len(r[1]) for r in rows)
    lines = [f"{a:<{w0}} | {b:<{w1}} | {c}".rstrip() for a, b, c in rows]
    lines.insert(1, f"{'-' * w0}-+-{'-' * w1}-+-----")
    return "\n".join(lines)


def any_failed(results: list[Result]) -> bool:
    return any(r.state.startswith("failed") for r in results)
