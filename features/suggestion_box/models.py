"""Data model shared by every unit. No I/O, no dependencies."""
from __future__ import annotations

import json
from dataclasses import dataclass, field, asdict

TOUCH_KINDS = ("tool", "cited", "injected")


@dataclass(frozen=True)
class Touch:
    path: str
    kind: str

    def __post_init__(self):
        if self.kind not in TOUCH_KINDS:
            raise ValueError(f"unknown touch kind {self.kind!r}; expected one of {TOUCH_KINDS}")


@dataclass
class TurnEvent:
    agent: str
    session_id: str
    operator: str
    ts: str
    role: str
    text: str
    touches: list[Touch] = field(default_factory=list)

    def __post_init__(self):
        # Spec §8: unattributed must be explicit, never defaulted to a real operator.
        if not self.operator:
            self.operator = "unknown"

    def to_json(self) -> str:
        return json.dumps(asdict(self), sort_keys=True)

    @staticmethod
    def from_json(s: str) -> "TurnEvent":
        d = json.loads(s)
        d["touches"] = [Touch(**t) for t in d.get("touches", [])]
        return TurnEvent(**d)
