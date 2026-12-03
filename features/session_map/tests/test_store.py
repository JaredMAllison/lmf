"""Task 2: storage. One file per chat, numbered per day; parallel chats must
never share a number; ids from outside are validated before touching paths."""
from datetime import datetime

from features.session_map.session_map import (
    bind_session, close_map, create_next, find_by_session, list_open, parse_map,
    summary_line, valid_map_id, valid_session_id,
)

NOW = datetime(2026, 1, 2, 9, 0)


def _ids(pairs):
    return [m.meta["map"] for _, m in pairs]


def test_create_numbers_sequentially(tmp_path):
    assert create_next(tmp_path, NOW, "A", None).name == "2026-01-02-01.md"
    assert create_next(tmp_path, NOW, "A", None).name == "2026-01-02-02.md"


def test_create_skips_number_taken_by_other_chat(tmp_path):
    (tmp_path / "2026-01-02-01.md").write_text("x")
    assert create_next(tmp_path, NOW, "A", None).name == "2026-01-02-02.md"


def test_list_open_excludes_closed_newest_first(tmp_path):
    paths = [create_next(tmp_path, NOW, "A", None) for _ in range(3)]
    close_map(paths[1], NOW)
    assert _ids(list_open(tmp_path)) == ["2026-01-02-03", "2026-01-02-01"]


def test_list_open_ignores_non_map_files(tmp_path):
    (tmp_path / "README.md").write_text("# not a map")
    create_next(tmp_path, NOW, "A", None)
    assert _ids(list_open(tmp_path)) == ["2026-01-02-01"]


def test_bind_then_find_without_duplicates(tmp_path):
    p = create_next(tmp_path, NOW, "A", None)
    later = datetime(2026, 1, 2, 10, 30)
    bind_session(p, "s-1", later)
    bind_session(p, "s-1", later)
    assert find_by_session(tmp_path, "s-1") == p
    meta = parse_map(p.read_text()).meta
    assert meta["sessions"] == ["s-1"]
    assert meta["updated"] == "2026-01-02 10:30"


def test_find_ignores_closed(tmp_path):
    p = create_next(tmp_path, NOW, "A", "s-1")
    close_map(p, NOW)
    assert find_by_session(tmp_path, "s-1") is None


def test_bind_rejects_hostile_session_id(tmp_path):
    p = create_next(tmp_path, NOW, "A", None)
    before = p.read_text()
    try:
        bind_session(p, "x\nstatus: closed", NOW)
        raise AssertionError("expected ValueError")
    except ValueError:
        pass
    assert p.read_text() == before


def test_rejects_hostile_ids():
    for bad in ["../x", "a/b", "a\nstatus: closed", "", "x" * 129]:
        assert not valid_session_id(bad)
    assert valid_session_id("0f272a6c-bdbf-41ee-92ed-1354c014898b")
    assert not valid_map_id("../2026-01-02-01")
    assert not valid_map_id("2026-01-02-01\n")
    assert valid_map_id("2026-01-02-01")


def test_summary_line(tmp_path):
    p = create_next(tmp_path, NOW, "A", None)
    p.write_text(p.read_text()
                 .replace("## Now\n", "## Now\n- Design work\n")
                 .replace("## Open\n", "## Open\n- a (waits: x)\n- b (waits: y)\n")
                 .replace("## Parked\n", "## Parked\n- c\n"))
    assert summary_line(parse_map(p.read_text())) == \
        "`2026-01-02-01` · now: Design work · 2 open, 1 parked · updated 2026-01-02 09:00"
