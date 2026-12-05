"""Community Project board model: pure data, no I/O.

A board is a plain JSON-able dict. `apply_op` is the only way it changes:
it validates one operation, applies it to a copy, and swaps the copy in only
on success, so a rejected op never leaves a half-applied board.
"""
from __future__ import annotations

import copy

NAME_MAX = 40
TEXT_MAX = 500

TILE = {
    "area": "areas",
    "review": "areas",
    "task": "tasks",
    "question": "questions",
    "answer": "questions",
    "supply": "supplies",
    "note": "logistics",
}

# Fields accepted by `add`, per kind: name -> (type, required)
ADD_FIELDS = {
    "area": {"name": (str, True)},
    "task": {"text": (str, True), "area_id": ((str, type(None)), False)},
    "question": {"text": (str, True)},
    "answer": {"question_id": (str, True), "text": (str, True)},
    "supply": {"text": (str, True)},
    "note": {"text": (str, True)},
}

EDITABLE = {
    "area": {"name"},
    "task": {"text", "area_id"},
    "question": {"text"},
    "answer": {"text"},
    "supply": {"text"},
    "note": {"text"},
}

SELF_REVIEW_REASON = "You worked on a task here, so someone else reviews it."


class OpError(Exception):
    """A rejected operation. `status` maps to an HTTP status code."""

    def __init__(self, status: int, message: str, current: dict | None = None):
        super().__init__(message)
        self.status = status
        self.message = message
        self.current = current


def norm(name: str) -> str:
    return name.strip().casefold()


# --- construction -----------------------------------------------------------

def new_board(project_id: str, title: str, deadline: str, roster: list[str], now: str) -> dict:
    return {
        "id": project_id,
        "title": title,
        "deadline": deadline,
        "roster": list(roster),
        "version": 0,
        "next_id": 1,
        "created_at": now,
        "items": [],
    }


def seed_board(seed: dict, now: str) -> dict:
    b = new_board(seed["id"], seed["title"], seed["deadline"], seed.get("roster", []), now)
    for area in seed.get("areas", []):
        a = _new_item(b, "area", "seed", now, {"name": area["name"]})
        for text in area.get("tasks", []):
            _new_item(b, "task", "seed", now, {"text": text, "area_id": a["id"]})
    for text in seed.get("tasks", []):
        _new_item(b, "task", "seed", now, {"text": text, "area_id": None})
    for kind, key in (("supply", "supplies"), ("question", "questions"), ("note", "notes")):
        for text in seed.get(key, []):
            _new_item(b, kind, "seed", now, {"text": text})
    return b


def _new_item(board: dict, kind: str, who: str, now: str, fields: dict) -> dict:
    item = {
        "id": f"i{board['next_id']}",
        "kind": kind,
        "rev": 1,
        "created_by": who,
        "created_at": now,
        "updated_at": now,
        "archived": False,
    }
    board["next_id"] += 1
    if kind == "task":
        item.update(status="open", claimed_by=None, done_by=None, involved=[], area_id=None)
    elif kind == "review":
        item.update(superseded=False, note="")
    elif kind == "question":
        item.update(resolved=False)
    elif kind == "supply":
        item.update(status="needed", got_by=None)
    item.update(fields)
    board["items"].append(item)
    return item


# --- queries ----------------------------------------------------------------

def _area_tasks(board: dict, area_id: str) -> list[dict]:
    return [i for i in board["items"] if i["kind"] == "task" and i["area_id"] == area_id]


def area_status(board: dict, area_id: str) -> str:
    live = [t for t in _area_tasks(board, area_id) if not t["archived"]]
    if any(t["status"] == "open" for t in live):
        return "not_ready"
    counted = [
        r for r in board["items"]
        if r["kind"] == "review" and r["area_id"] == area_id
        and not r["archived"] and not r["superseded"]
    ]
    if not counted:
        return "needs_review"
    return "passing" if counted[-1]["verdict"] == "pass" else "failed"


def _involved(board: dict, area_id: str) -> set[str]:
    names: set[str] = set()
    for t in _area_tasks(board, area_id):
        names.update(t["involved"])
    return names


def can_review(board: dict, area_id: str, who: str) -> tuple[bool, str]:
    if norm(who) in _involved(board, area_id):
        return False, SELF_REVIEW_REASON
    return True, ""


def view(board: dict) -> dict:
    v = copy.deepcopy(board)
    areas = [i["id"] for i in board["items"] if i["kind"] == "area"]
    v["area_status"] = {a: area_status(board, a) for a in areas}
    v["area_involved"] = {a: sorted(_involved(board, a)) for a in areas}
    return v


# --- validation helpers -----------------------------------------------------

def _arg(args: dict, key: str, types, required: bool = True):
    if key not in args:
        if required:
            raise OpError(400, f"missing '{key}'")
        return None
    val = args[key]
    if not isinstance(val, types) or isinstance(val, bool) and bool not in _as_tuple(types):
        raise OpError(400, f"'{key}' has the wrong type")
    return val


def _as_tuple(types) -> tuple:
    return types if isinstance(types, tuple) else (types,)


def _encodable(val: str) -> bool:
    try:
        val.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def _check_text(key: str, val, allow_empty: bool = False) -> None:
    if not isinstance(val, str):
        return
    if not _encodable(val):
        raise OpError(400, f"'{key}' contains characters that can't be saved")
    if len(val) > TEXT_MAX:
        raise OpError(400, f"'{key}' is longer than {TEXT_MAX} characters")
    if not allow_empty and key in ("text", "name") and not val.strip():
        raise OpError(400, f"'{key}' can't be empty")


def _get(board: dict, item_id) -> dict:
    if not isinstance(item_id, str):
        raise OpError(400, "'id' has the wrong type")
    for i in board["items"]:
        if i["id"] == item_id:
            return i
    raise OpError(404, "no such item")


def _get_kind(board: dict, item_id, kinds: tuple[str, ...]) -> dict:
    item = _get(board, item_id)
    if item["kind"] not in kinds:
        raise OpError(400, f"can't do that to a {item['kind']}")
    return item


def _check_rev(item: dict, args: dict) -> None:
    rev = _arg(args, "rev", int)
    if rev != item["rev"]:
        raise OpError(409, "someone just changed this", copy.deepcopy(item))


def _check_ref(board: dict, item_id, kind: str) -> None:
    if item_id is None:
        return
    if not any(i["id"] == item_id and i["kind"] == kind for i in board["items"]):
        raise OpError(400, f"no such {kind}")


def _validate_fields(board: dict, kind: str, fields, allowed: dict, partial: bool) -> dict:
    if not isinstance(fields, dict) or (partial and not fields):
        raise OpError(400, "'fields' must be a non-empty object" if partial else "'fields' must be an object")
    for key in fields:
        if key not in allowed:
            raise OpError(400, f"unknown field '{key}'")
    for key, (types, required) in allowed.items():
        if key in fields:
            if not isinstance(fields[key], types):
                raise OpError(400, f"'{key}' has the wrong type")
            _check_text(key, fields[key])
        elif required and not partial:
            raise OpError(400, f"missing '{key}'")
    if "area_id" in fields:
        _check_ref(board, fields["area_id"], "area")
    if "question_id" in fields:
        _check_ref(board, fields["question_id"], "question")
    return fields


# --- mutation helpers -------------------------------------------------------

def _touch(item: dict, now: str) -> None:
    item["rev"] += 1
    item["updated_at"] = now


def _supersede(board: dict, area_id, now: str) -> None:
    if area_id is None:
        return
    for r in board["items"]:
        if r["kind"] == "review" and r["area_id"] == area_id and not r["superseded"]:
            r["superseded"] = True
            _touch(r, now)


def _is_open_task(item: dict) -> bool:
    return item["kind"] == "task" and item["status"] == "open" and not item["archived"]


def _entry(now: str, who: str, action: str, item: dict, before: dict | None) -> dict:
    return {
        "at": now,
        "who": who,
        "tile": TILE[item["kind"]],
        "item_id": item["id"],
        "action": action,
        "before": before,
        "after": copy.deepcopy(item),
    }


def _snap(item: dict) -> dict:
    return copy.deepcopy(item)


# --- ops --------------------------------------------------------------------

def _op_add(b, who, key, args, now):
    kind = _arg(args, "kind", str)
    if kind not in ADD_FIELDS:
        raise OpError(400, f"can't add a '{kind}'")
    fields = _validate_fields(b, kind, args.get("fields"), ADD_FIELDS[kind], partial=False)
    item = _new_item(b, kind, who, now, dict(fields))
    if _is_open_task(item):
        _supersede(b, item["area_id"], now)
    return [_entry(now, who, "add", item, None)]


def _op_edit(b, who, key, args, now):
    item = _get(b, args.get("id"))
    if item["kind"] not in EDITABLE:
        raise OpError(400, f"a {item['kind']} can't be edited; archive it and add a new one")
    _check_rev(item, args)
    allowed = {k: v for k, v in ADD_FIELDS[item["kind"]].items() if k in EDITABLE[item["kind"]]}
    fields = _validate_fields(b, item["kind"], args.get("fields"), allowed, partial=True)
    before = _snap(item)
    item.update(fields)
    _touch(item, now)
    if "area_id" in fields and fields["area_id"] != before.get("area_id") and item["kind"] == "task" and not item["archived"]:
        _supersede(b, item["area_id"], now)
    return [_entry(now, who, "edit", item, before)]


def _op_archive(b, who, key, args, now, archived=True):
    item = _get(b, args.get("id"))
    _check_rev(item, args)
    if item["archived"] == archived:
        return []
    before = _snap(item)
    item["archived"] = archived
    _touch(item, now)
    if not archived and _is_open_task(item):
        _supersede(b, item["area_id"], now)
    return [_entry(now, who, "archive" if archived else "restore", item, before)]


def _op_restore(b, who, key, args, now):
    return _op_archive(b, who, key, args, now, archived=False)


def _claim(item, who, key, now):
    before = _snap(item)
    item["claimed_by"] = who
    if key not in item["involved"]:
        item["involved"].append(key)
    _touch(item, now)
    return before


def _op_claim(b, who, key, args, now):
    item = _get_kind(b, _arg(args, "id", str), ("task",))
    if item["claimed_by"] is not None:
        if norm(item["claimed_by"]) == key:
            return []
        raise OpError(409, f"{item['claimed_by']} already has this In Progress", copy.deepcopy(item))
    before = _claim(item, who, key, now)
    return [_entry(now, who, "claim", item, before)]


def _op_unclaim(b, who, key, args, now):
    item = _get_kind(b, _arg(args, "id", str), ("task",))
    if item["claimed_by"] is None:
        return []
    before = _snap(item)
    item["claimed_by"] = None
    _touch(item, now)
    return [_entry(now, who, "unclaim", item, before)]


def _op_complete(b, who, key, args, now):
    item = _get_kind(b, _arg(args, "id", str), ("task", "supply"))
    entries = []
    if item["kind"] == "supply":
        if item["status"] == "got":
            return []
        before = _snap(item)
        item.update(status="got", got_by=who)
        _touch(item, now)
        return [_entry(now, who, "complete", item, before)]
    if item["status"] == "done":
        return []
    if item["claimed_by"] is None:
        before = _claim(item, who, key, now)
        entries.append(_entry(now, who, "claim", item, before))
    before = _snap(item)
    item.update(status="done", done_by=who)
    if key not in item["involved"]:
        item["involved"].append(key)
    _touch(item, now)
    entries.append(_entry(now, who, "complete", item, before))
    return entries


def _op_reopen(b, who, key, args, now):
    item = _get_kind(b, _arg(args, "id", str), ("task", "supply"))
    before = _snap(item)
    if item["kind"] == "supply":
        if item["status"] == "needed":
            return []
        item.update(status="needed", got_by=None)
    else:
        if item["status"] == "open":
            return []
        item.update(status="open", done_by=None)
    _touch(item, now)
    if _is_open_task(item):
        _supersede(b, item["area_id"], now)
    return [_entry(now, who, "reopen", item, before)]


def _op_review(b, who, key, args, now):
    area_id = _arg(args, "area_id", str)
    verdict = _arg(args, "verdict", str)
    note = _arg(args, "note", str, required=False) or ""
    if verdict not in ("pass", "fail"):
        raise OpError(400, "verdict must be 'pass' or 'fail'")
    _check_text("note", note, allow_empty=True)
    _get_kind(b, area_id, ("area",))
    if area_status(b, area_id) == "not_ready":
        raise OpError(409, "Finish all tasks in this area first.")
    ok, reason = can_review(b, area_id, who)
    if not ok:
        raise OpError(403, reason)
    item = _new_item(b, "review", who, now, {"area_id": area_id, "verdict": verdict, "note": note})
    return [_entry(now, who, "review", item, None)]


def _op_resolve(b, who, key, args, now):
    item = _get_kind(b, _arg(args, "id", str), ("question",))
    resolved = _arg(args, "resolved", bool)
    if item["resolved"] == resolved:
        return []
    before = _snap(item)
    item["resolved"] = resolved
    _touch(item, now)
    return [_entry(now, who, "resolve" if resolved else "unresolve", item, before)]


OPS = {
    "add": _op_add,
    "edit": _op_edit,
    "archive": _op_archive,
    "restore": _op_restore,
    "claim": _op_claim,
    "unclaim": _op_unclaim,
    "complete": _op_complete,
    "reopen": _op_reopen,
    "review": _op_review,
    "resolve": _op_resolve,
}


def apply_op(board: dict, who: str, op: str, args: dict, now: str) -> list[dict]:
    """Apply one operation. On success the board changes in place, its version
    goes up by one (if anything changed), and the log entries are returned.
    On failure raises OpError and the board is untouched."""
    if not isinstance(who, str) or not who.strip():
        raise OpError(400, "pick a name first")
    who = who.strip()
    if not _encodable(who):
        raise OpError(400, "that name contains characters that can't be saved")
    if len(who) > NAME_MAX:
        raise OpError(400, f"names are at most {NAME_MAX} characters")
    if op not in OPS:
        raise OpError(400, f"unknown operation '{op}'")
    if not isinstance(args, dict):
        raise OpError(400, "'args' must be an object")
    work = copy.deepcopy(board)
    entries = OPS[op](work, who, norm(who), args, now)
    if entries:
        work["version"] += 1
        board.clear()
        board.update(work)
    return entries
