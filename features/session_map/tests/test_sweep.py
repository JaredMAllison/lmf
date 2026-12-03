"""Task 3: the closing sweep. Open and Parked lines go to the inbox verbatim,
tagged with their map; every open map is closed; the inbox is only appended to."""
from datetime import datetime

from features.session_map.session_map import (
    create_next, inbox_line, Item, list_open, open_items, sweep,
)

DAY = datetime(2026, 1, 2, 9, 0)
NIGHT = datetime(2026, 1, 2, 22, 0)


def _map(tmp_path, open_=(), parked=()):
    p = create_next(tmp_path, DAY, "A", None)
    t = p.read_text()
    t = t.replace("## Open\n", "## Open\n" + "".join(f"- {x}\n" for x in open_))
    t = t.replace("## Parked\n", "## Parked\n" + "".join(f"- {x}\n" for x in parked))
    p.write_text(t)
    return p


def test_sweep_writes_items_and_closes(tmp_path):
    maps = tmp_path / "maps"
    _map(maps, open_=["A (waits: x)"], parked=["B"])
    inbox = tmp_path / "Inbox.md"
    inbox.write_text("- old\n")
    assert sweep(maps, inbox, NIGHT, skip=set()) == 2
    assert inbox.read_text() == (
        "- old\n"
        "- 2026-01-02 22:00 — [map 2026-01-02-01] A (waits: x)\n"
        "- 2026-01-02 22:00 — [map 2026-01-02-01] B\n"
    )
    assert list_open(maps) == []


def test_sweep_skips_promoted_or_dropped(tmp_path):
    maps = tmp_path / "maps"
    _map(maps, open_=["A"], parked=["B"])
    inbox = tmp_path / "Inbox.md"
    inbox.write_text("")
    assert sweep(maps, inbox, NIGHT, skip={1}) == 1
    assert "] A" not in inbox.read_text() and "] B" in inbox.read_text()
    assert list_open(maps) == []


def test_empty_map_closed_without_lines(tmp_path):
    maps = tmp_path / "maps"
    _map(maps)
    inbox = tmp_path / "Inbox.md"
    inbox.write_text("- old\n")
    assert sweep(maps, inbox, NIGHT, skip=set()) == 0
    assert inbox.read_text() == "- old\n"
    assert list_open(maps) == []


def test_inbox_without_trailing_newline(tmp_path):
    maps = tmp_path / "maps"
    _map(maps, open_=["A"])
    inbox = tmp_path / "Inbox.md"
    inbox.write_text("- old")
    sweep(maps, inbox, NIGHT, skip=set())
    assert inbox.read_text().startswith("- old\n- 2026-01-02 22:00 — [map 2026-01-02-01] A\n")


def test_open_items_order_oldest_map_first(tmp_path):
    _map(tmp_path, open_=["first-open"], parked=["first-parked"])
    _map(tmp_path, open_=["second-open"])
    assert [i.text for i in open_items(tmp_path)] == ["first-open", "first-parked", "second-open"]
    assert open_items(tmp_path)[1] == Item("2026-01-02-01", "Parked", "first-parked")


def test_inbox_line_flattens_newlines():
    line = inbox_line(Item("2026-01-02-01", "Open", "a\r\nb"), NIGHT)
    assert line == "- 2026-01-02 22:00 — [map 2026-01-02-01] a b\n"
