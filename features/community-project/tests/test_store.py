"""Store tests: the only module that touches the disk."""
import json
import os

import pytest

from community_project.model import new_board
from community_project.store import Store

NOW = "2026-01-01T10:00"


def _board(pid="spring-clean", title="Spring clean", deadline="2026-01-03T09:00"):
    return new_board(pid, title, deadline, ["alice"], NOW)


def test_create_load_roundtrip(tmp_path):
    s = Store(tmp_path)
    s.create(_board())
    assert s.load("spring-clean")["title"] == "Spring clean"


def test_create_refuses_existing(tmp_path):
    s = Store(tmp_path)
    s.create(_board())
    with pytest.raises(FileExistsError):
        s.create(_board())


@pytest.mark.parametrize("bad", ["../x", "A", "a" * 65, "", "a/b", "a.json"])
def test_invalid_id_rejected(tmp_path, bad):
    s = Store(tmp_path)
    assert s.valid_id(bad) is False
    with pytest.raises(KeyError):
        s.load(bad)


def test_missing_project_keyerror(tmp_path):
    with pytest.raises(KeyError):
        Store(tmp_path).load("nope")


def test_save_crash_keeps_old(tmp_path, monkeypatch):
    s = Store(tmp_path)
    b = _board()
    s.create(b)
    b["title"] = "Changed"

    def boom(*a, **k):
        raise OSError("disk died")

    monkeypatch.setattr(os, "replace", boom)
    with pytest.raises(OSError):
        s.save(b)
    monkeypatch.undo()
    assert s.load("spring-clean")["title"] == "Spring clean"


def test_log_append_only_and_order(tmp_path):
    s = Store(tmp_path)
    s.create(_board())
    s.append_log("spring-clean", [{"n": 1}, {"n": 2}])
    s.append_log("spring-clean", [{"n": 3}])
    assert [e["n"] for e in s.read_log("spring-clean")] == [1, 2, 3]


def test_log_skips_partial_line(tmp_path):
    s = Store(tmp_path)
    s.create(_board())
    s.append_log("spring-clean", [{"n": 1}])
    with open(tmp_path / "spring-clean.log.jsonl", "a") as f:
        f.write('{"n": 2')  # crash mid-line
    assert [e["n"] for e in s.read_log("spring-clean")] == [1]


def test_list_projects(tmp_path):
    s = Store(tmp_path)
    s.create(_board("b-proj", "B", "2026-02-01T00:00"))
    s.create(_board("a-proj", "A", "2026-01-01T00:00"))
    (tmp_path / "junk.json.tmp").write_text("{}")
    got = s.list_projects()
    assert sorted(p["id"] for p in got) == ["a-proj", "b-proj"]
    assert {"id", "title", "deadline"} == set(got[0])
