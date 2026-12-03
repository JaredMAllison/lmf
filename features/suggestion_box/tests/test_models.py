import pytest
from features.suggestion_box.models import Touch, TurnEvent


def test_turnevent_json_roundtrip_preserves_touches():
    """A TurnEvent must survive serialization intact — the ledger and the SSE
    stream both move these across process boundaries."""
    ev = TurnEvent(
        agent="claude",
        session_id="abc-123",
        operator="jared",
        ts="2026-08-01T15:43:00-07:00",
        role="assistant",
        text="the rule was in context and lost anyway",
        touches=[
            Touch(path="System/Memory/feedback_x.md", kind="injected"),
            Touch(path="Projects/lmf.md", kind="tool"),
        ],
    )
    restored = TurnEvent.from_json(ev.to_json())
    assert restored == ev
    assert restored.touches[0].kind == "injected"


def test_turnevent_rejects_unknown_touch_kind():
    """Only three kinds exist; a typo must fail loudly rather than silently
    producing a row that renders no icon."""
    with pytest.raises(ValueError):
        Touch(path="a.md", kind="referenced")


def test_operator_defaults_to_unknown_not_jared():
    """Spec §8: an unattributed turn must never be recorded as jared —
    that would put another operator's words in his voice."""
    ev = TurnEvent(agent="claude", session_id="s", operator="", ts="t",
                   role="user", text="hi", touches=[])
    assert ev.operator == "unknown"
