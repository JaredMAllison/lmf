"""Model tests: ops, conflicts, and the peer-review pass rule.

Each test pins one behaviour from the spec (§6.1-6.2, §6.10).
"""
import json
from pathlib import Path

import pytest

from community_project.model import (
    OpError,
    apply_op,
    area_status,
    can_review,
    seed_board,
    view,
)

NOW = "2026-01-01T10:00"


def _area(board):
    return next(i for i in board["items"] if i["kind"] == "area")


def _tasks(board):
    return [i for i in board["items"] if i["kind"] == "task"]


def _item(board, item_id):
    return next(i for i in board["items"] if i["id"] == item_id)


def _finish_all(board, who="alice"):
    for t in _tasks(board):
        if t["status"] == "open" and not t["archived"]:
            apply_op(board, who, "complete", {"id": t["id"]}, NOW)


def test_add_task_logs_and_bumps_version(board):
    v = board["version"]
    entries = apply_op(
        board, "alice", "add",
        {"kind": "task", "fields": {"text": "Take out trash", "area_id": None}}, NOW,
    )
    assert board["version"] == v + 1
    assert len(entries) == 1
    e = entries[0]
    assert e["who"] == "alice" and e["tile"] == "tasks" and e["action"] == "add"
    assert e["before"] is None and e["after"]["text"] == "Take out trash"
    new = _item(board, e["item_id"])
    assert new["rev"] == 1 and new["status"] == "open" and new["created_by"] == "alice"


def test_blank_name_rejected(board):
    v = board["version"]
    t = _tasks(board)[0]
    with pytest.raises(OpError) as ex:
        apply_op(board, "  ", "claim", {"id": t["id"]}, NOW)
    assert ex.value.status == 400
    assert board["version"] == v
    assert _item(board, t["id"])["claimed_by"] is None


def test_stale_rev_conflict(board):
    t = _tasks(board)[0]
    apply_op(board, "alice", "edit", {"id": t["id"], "rev": 1, "fields": {"text": "Newer"}}, NOW)
    with pytest.raises(OpError) as ex:
        apply_op(board, "bob", "edit", {"id": t["id"], "rev": 1, "fields": {"text": "Older"}}, NOW)
    assert ex.value.status == 409
    assert ex.value.current["text"] == "Newer"
    assert _item(board, t["id"])["text"] == "Newer"


def test_claim_conflict_and_idempotent(board):
    t = _tasks(board)[0]
    apply_op(board, "alice", "claim", {"id": t["id"]}, NOW)
    apply_op(board, "Alice ", "claim", {"id": t["id"]}, NOW)  # same person: fine
    with pytest.raises(OpError) as ex:
        apply_op(board, "bob", "claim", {"id": t["id"]}, NOW)
    assert ex.value.status == 409
    assert ex.value.current["claimed_by"] == "alice"


def test_complete_unclaimed_autoclaims(board):
    t = _tasks(board)[0]
    entries = apply_op(board, "bob", "complete", {"id": t["id"]}, NOW)
    assert [e["action"] for e in entries] == ["claim", "complete"]
    item = _item(board, t["id"])
    assert item["claimed_by"] == "bob" and item["done_by"] == "bob"
    assert item["status"] == "done"


def test_review_blocked_until_tasks_done(board):
    a = _area(board)
    apply_op(board, "alice", "complete", {"id": _tasks(board)[0]["id"]}, NOW)
    with pytest.raises(OpError) as ex:
        apply_op(board, "carol", "review", {"area_id": a["id"], "verdict": "pass", "note": ""}, NOW)
    assert ex.value.status == 409
    assert area_status(board, a["id"]) == "not_ready"


def test_self_review_blocked(board):
    a = _area(board)
    t1, t2 = _tasks(board)
    apply_op(board, "alice", "claim", {"id": t1["id"]}, NOW)
    apply_op(board, "alice", "unclaim", {"id": t1["id"]}, NOW)
    apply_op(board, "bob", "complete", {"id": t1["id"]}, NOW)
    apply_op(board, "bob", "complete", {"id": t2["id"]}, NOW)
    for who in ("alice", "bob"):
        ok, reason = can_review(board, a["id"], who)
        assert not ok and reason
        with pytest.raises(OpError) as ex:
            apply_op(board, who, "review", {"area_id": a["id"], "verdict": "pass", "note": ""}, NOW)
        assert ex.value.status == 403
    apply_op(board, "carol", "review", {"area_id": a["id"], "verdict": "pass", "note": ""}, NOW)
    assert area_status(board, a["id"]) == "passing"


def test_unclaimed_then_still_blocked(board):
    a = _area(board)
    t = _tasks(board)[0]
    apply_op(board, "alice", "claim", {"id": t["id"]}, NOW)
    apply_op(board, "alice", "unclaim", {"id": t["id"]}, NOW)
    assert can_review(board, a["id"], "alice")[0] is False


def test_pass_then_fail_then_pass(board):
    a = _area(board)
    _finish_all(board, "alice")
    assert area_status(board, a["id"]) == "needs_review"
    apply_op(board, "bob", "review", {"area_id": a["id"], "verdict": "pass", "note": ""}, NOW)
    assert area_status(board, a["id"]) == "passing"
    apply_op(board, "carol", "review", {"area_id": a["id"], "verdict": "fail", "note": "sticky"}, NOW)
    assert area_status(board, a["id"]) == "failed"
    apply_op(board, "bob", "review", {"area_id": a["id"], "verdict": "pass", "note": "fixed"}, NOW)
    assert area_status(board, a["id"]) == "passing"


def test_reopen_clears_pass(board):
    a = _area(board)
    _finish_all(board, "alice")
    apply_op(board, "bob", "review", {"area_id": a["id"], "verdict": "pass", "note": ""}, NOW)
    t = _tasks(board)[0]
    apply_op(board, "carol", "reopen", {"id": t["id"]}, NOW)
    assert area_status(board, a["id"]) == "not_ready"
    apply_op(board, "alice", "complete", {"id": t["id"]}, NOW)
    assert area_status(board, a["id"]) == "needs_review"


def test_add_open_task_clears_pass(board):
    a = _area(board)
    _finish_all(board, "alice")
    apply_op(board, "bob", "review", {"area_id": a["id"], "verdict": "pass", "note": ""}, NOW)
    apply_op(board, "carol", "add", {"kind": "task", "fields": {"text": "Oven", "area_id": a["id"]}}, NOW)
    assert area_status(board, a["id"]) == "not_ready"


def test_move_open_task_in_clears_pass(board):
    a = _area(board)
    _finish_all(board, "alice")
    apply_op(board, "bob", "review", {"area_id": a["id"], "verdict": "pass", "note": ""}, NOW)
    entries = apply_op(board, "carol", "add", {"kind": "task", "fields": {"text": "Stray", "area_id": None}}, NOW)
    stray = _item(board, entries[0]["item_id"])
    apply_op(board, "carol", "edit", {"id": stray["id"], "rev": stray["rev"], "fields": {"area_id": a["id"]}}, NOW)
    assert area_status(board, a["id"]) == "not_ready"
    apply_op(board, "carol", "complete", {"id": stray["id"]}, NOW)
    assert area_status(board, a["id"]) == "needs_review"


def test_archived_review_not_counted(board):
    a = _area(board)
    _finish_all(board, "alice")
    apply_op(board, "bob", "review", {"area_id": a["id"], "verdict": "pass", "note": ""}, NOW)
    entries = apply_op(board, "carol", "review", {"area_id": a["id"], "verdict": "fail", "note": "oops"}, NOW)
    rev = _item(board, entries[0]["item_id"])
    apply_op(board, "carol", "archive", {"id": rev["id"], "rev": rev["rev"]}, NOW)
    assert area_status(board, a["id"]) == "passing"


def test_name_normalized(board):
    a = _area(board)
    apply_op(board, "Alice ", "complete", {"id": _tasks(board)[0]["id"]}, NOW)
    assert can_review(board, a["id"], "alice")[0] is False
    assert can_review(board, a["id"], "ALICE")[0] is False


@pytest.mark.parametrize(
    "op,args",
    [
        ("nuke", {}),
        ("claim", {"id": 5}),
        ("claim", {}),
        ("add", {"kind": "review", "fields": {}}),
        ("add", {"kind": "task", "fields": {"text": "x", "bogus": 1}}),
        ("review", {"area_id": "i1", "verdict": "maybe", "note": ""}),
        ("add", {"kind": "task", "fields": {"text": "x" * 501, "area_id": None}}),
    ],
)
def test_unknown_op_and_bad_types(board, op, args):
    v = board["version"]
    with pytest.raises(OpError) as ex:
        apply_op(board, "alice", op, args, NOW)
    assert ex.value.status == 400
    assert board["version"] == v


def test_unknown_id_404(board):
    with pytest.raises(OpError) as ex:
        apply_op(board, "alice", "claim", {"id": "i999"}, NOW)
    assert ex.value.status == 404


def test_seed_board_builds_items():
    seed = json.loads((Path(__file__).parent.parent / "examples" / "seed.example.json").read_text())
    b = seed_board(seed, NOW)
    areas = [i for i in b["items"] if i["kind"] == "area"]
    tasks = [i for i in b["items"] if i["kind"] == "task"]
    assert len(areas) == 1 and len(tasks) == 2
    assert all(t["area_id"] == areas[0]["id"] for t in tasks)
    kinds = {i["kind"] for i in b["items"]}
    assert {"supply", "question", "note"} <= kinds
    assert all(i["created_by"] == "seed" for i in b["items"])
    assert b["version"] == 0 and b["roster"] == ["alice", "bob", "carol"]


def test_supply_got(board):
    entries = apply_op(board, "alice", "add", {"kind": "supply", "fields": {"text": "Bags"}}, NOW)
    sid = entries[0]["item_id"]
    apply_op(board, "bob", "complete", {"id": sid}, NOW)
    s = _item(board, sid)
    assert s["status"] == "got" and s["got_by"] == "bob"
    assert entries[0]["tile"] == "supplies"
    apply_op(board, "bob", "reopen", {"id": sid}, NOW)
    assert _item(board, sid)["status"] == "needed"


def test_question_answer_resolve(board):
    q = apply_op(board, "alice", "add", {"kind": "question", "fields": {"text": "When?"}}, NOW)[0]
    a = apply_op(board, "bob", "add", {"kind": "answer", "fields": {"question_id": q["item_id"], "text": "9am"}}, NOW)[0]
    assert a["tile"] == "questions"
    apply_op(board, "alice", "resolve", {"id": q["item_id"], "resolved": True}, NOW)
    assert _item(board, q["item_id"])["resolved"] is True


def test_view_includes_status_and_involved(board):
    a = _area(board)
    apply_op(board, "Bob", "claim", {"id": _tasks(board)[0]["id"]}, NOW)
    v = view(board)
    assert v["area_status"][a["id"]] == "not_ready"
    assert v["area_involved"][a["id"]] == ["bob"]


# --- final-review fixes ------------------------------------------------------

def test_edit_review_is_400_not_crash(board):
    a = _area(board)
    _finish_all(board, "alice")
    r = apply_op(board, "bob", "review", {"area_id": a["id"], "verdict": "pass", "note": ""}, NOW)[0]
    with pytest.raises(OpError) as ex:
        apply_op(board, "bob", "edit", {"id": r["item_id"], "rev": 1, "fields": {"note": "x"}}, NOW)
    assert ex.value.status == 400


def test_lone_surrogate_text_rejected(board):
    with pytest.raises(OpError) as ex:
        apply_op(board, "alice", "add", {"kind": "task", "fields": {"text": "bad \ud800", "area_id": None}}, NOW)
    assert ex.value.status == 400
    with pytest.raises(OpError) as ex:
        apply_op(board, "al\ud800", "claim", {"id": _tasks(board)[0]["id"]}, NOW)
    assert ex.value.status == 400


def test_move_done_task_in_clears_pass(board):
    a = _area(board)
    _finish_all(board, "alice")
    apply_op(board, "bob", "review", {"area_id": a["id"], "verdict": "pass", "note": ""}, NOW)
    t = apply_op(board, "carol", "add", {"kind": "task", "fields": {"text": "Elsewhere", "area_id": None}}, NOW)[0]
    apply_op(board, "carol", "complete", {"id": t["item_id"]}, NOW)
    item = _item(board, t["item_id"])
    apply_op(board, "carol", "edit", {"id": item["id"], "rev": item["rev"], "fields": {"area_id": a["id"]}}, NOW)
    assert area_status(board, a["id"]) == "needs_review"
