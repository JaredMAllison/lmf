"""Final-review fixes. Each test reproduces a confirmed finding."""
import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import pytest
import yaml

from features.session_map.session_map import (
    bind_session, create_next, find_by_session, list_open, open_items, parse_map,
    set_meta, sweep, items_fingerprint, StaleItems,
)

NOW = datetime(2026, 1, 2, 9, 0)
SCRIPT = Path(__file__).resolve().parent.parent / "session_map.py"


# Important 1: --assistant must not corrupt the frontmatter
@pytest.mark.parametrize("bad", ["X\n---", "X\nstatus: closed", "X\rY", "X\x00"])
def test_assistant_with_control_chars_rejected(tmp_path, bad):
    with pytest.raises(ValueError):
        create_next(tmp_path, NOW, bad, None)
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("name", ['Bot "A": v2', "- dash", "yes", "", "a#b", "*star"])
def test_awkward_assistant_names_round_trip(tmp_path, name):
    p = create_next(tmp_path, NOW, name, "s-1")
    text = p.read_text()
    meta = parse_map(text).meta
    assert meta["assistant"] == name and meta["author"] == name
    assert meta["sessions"] == ["s-1"] and meta["status"] == "open"
    # judged by a real YAML reader, as Obsidian would read it
    y = yaml.safe_load(text.split("---", 2)[1])
    assert y["assistant"] == name and y["author"] == name and y["sessions"] == ["s-1"]


# Important 3: sweep numbering must match what the operator saw
def _map_with(tmp_path, open_):
    p = create_next(tmp_path, NOW, "A", None)
    p.write_text(p.read_text().replace("## Open\n", "## Open\n" + "".join(f"- {x}\n" for x in open_)))
    return p


def test_sweep_refuses_when_items_changed(tmp_path):
    maps, inbox = tmp_path / "m", tmp_path / "Inbox.md"
    p = _map_with(maps, ["a", "b"])
    fp = items_fingerprint(open_items(maps))
    p.write_text(p.read_text().replace("- a\n", "- new\n- a\n"))  # a parallel chat edits
    with pytest.raises(StaleItems):
        sweep(maps, inbox, NOW, skip={2}, expect=fp)
    assert not inbox.exists()
    assert len(list_open(maps)) == 1


def test_sweep_closes_only_maps_it_read(tmp_path, monkeypatch):
    maps, inbox = tmp_path / "m", tmp_path / "Inbox.md"
    _map_with(maps, ["a"])
    import features.session_map.session_map as sm
    real = sm.list_open
    calls = []

    def list_then_new_map(d):
        result = real(d)
        if not calls:
            _map_with(maps, ["late"])  # a chat starts a map mid-sweep
        calls.append(1)
        return result
    monkeypatch.setattr(sm, "list_open", list_then_new_map)
    sweep(maps, inbox, NOW, skip=set())
    monkeypatch.setattr(sm, "list_open", real)
    assert [m.meta["map"] for _, m in list_open(maps)] == ["2026-01-02-02"]
    assert "late" not in inbox.read_text()


# Important 4: Obsidian block lists and single-string sessions
OBSIDIAN = """---
map: 2026-01-02-01
type: session-map
status: open
sessions:
  - s-1
  - s-2
---

## Done

## Now

## Open

## Parked
"""


def test_block_list_sessions_parsed(tmp_path):
    assert parse_map(OBSIDIAN).meta["sessions"] == ["s-1", "s-2"]
    (tmp_path / "2026-01-02-01.md").write_text(OBSIDIAN)
    assert find_by_session(tmp_path, "s-2") is not None


def test_bind_on_block_list_rewrites_cleanly(tmp_path):
    p = tmp_path / "2026-01-02-01.md"
    p.write_text(OBSIDIAN)
    bind_session(p, "s-3", NOW)
    text = p.read_text()
    assert "  - s-1" not in text
    assert parse_map(text).meta["sessions"] == ["s-1", "s-2", "s-3"]


def test_string_sessions_is_not_substring_match(tmp_path):
    p = tmp_path / "2026-01-02-01.md"
    p.write_text(OBSIDIAN.replace("sessions:\n  - s-1\n  - s-2\n", "sessions: s-12\n"))
    assert find_by_session(tmp_path, "s-1") is None
    assert find_by_session(tmp_path, "s-12") == p


# Minor 1 (upgraded): heading case and trailing colon
def test_heading_case_and_colon_tolerated():
    m = parse_map("## open\n- a\n## Parked:\n- b\n")
    assert m.sections["Open"] == ["a"] and m.sections["Parked"] == ["b"]


# Minor 2 (upgraded): one unreadable file must not break the listing
def test_bad_files_do_not_break_listing(tmp_path):
    (tmp_path / "2026-01-02-01.md").write_bytes(b"---\nstatus: open\n---\n## Open\n- \xff\xfe bad\n")
    (tmp_path / "2026-01-02-02.md").mkdir()
    create_next(tmp_path, NOW, "A", None)  # becomes -03
    assert [m.meta.get("map") for _, m in list_open(tmp_path)] == ["2026-01-02-03", None]
    assert len(open_items(tmp_path)) == 1


# Minor 4 (upgraded): printed commands are runnable and isolated
def test_start_prints_runnable_isolated_command(tmp_path):
    d = tmp_path / "with space"
    r = subprocess.run([sys.executable, str(SCRIPT), "--dir", str(d), "--lmf", "/opt/lmf", "start"],
                       input=json.dumps({"session_id": "s-1"}), capture_output=True, text=True)
    assert r.returncode == 0
    assert "git -C /opt/lmf show main:features/session_map/session_map.py" in r.stdout
    assert 'python3 -I "$f"' in r.stdout
    assert f"--dir '{d}'" in r.stdout


def test_cli_sweep_requires_matching_fingerprint(tmp_path):
    maps, inbox = tmp_path / "m", tmp_path / "Inbox.md"
    _map_with(maps, ["a"])
    run = lambda *a: subprocess.run([sys.executable, str(SCRIPT), "--dir", str(maps), *a],
                                    capture_output=True, text=True)
    out = run("items").stdout.splitlines()
    assert out[-1].startswith("fingerprint: ")
    fp = out[-1].split(": ", 1)[1]
    assert run("sweep", "--inbox", str(inbox), "--expect", "000000000000").returncode == 2
    assert run("sweep", "--inbox", str(inbox), "--expect", fp).returncode == 0
    assert "] a" in inbox.read_text()
