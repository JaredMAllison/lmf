"""Task 4: the command line, run as a standalone file the way an instance runs
it from main. The start hook must never fail a session, whatever it is fed."""
import json
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "session_map.py"
NOW = ["--now", "2026-01-02 09:00"]


def run(d, *args, stdin=""):
    r = subprocess.run([sys.executable, str(SCRIPT), "--dir", str(d), *NOW, *args],
                       input=stdin, capture_output=True, text=True)
    return r.returncode, r.stdout


def hook(sid, source="startup"):
    return json.dumps({"session_id": sid, "source": source})


def test_start_none_open(tmp_path):
    rc, out = run(tmp_path, "start", stdin=hook("s-1"))
    assert rc == 0
    assert out.startswith("Session map: none open. Start one silently at the first substantive exchange:")
    assert f'--dir {tmp_path} new --assistant "<name>" --session-id s-1' in out


def test_new_then_start_lists_open_maps(tmp_path):
    rc, out = run(tmp_path, "new", "--assistant", "A")
    assert rc == 0 and out.strip().endswith("2026-01-02-01.md")
    rc, out = run(tmp_path, "start", stdin=hook("s-2"))
    assert rc == 0
    assert "Session map: open maps exist. Ask the operator once: continue one, or start new?" in out
    assert "`2026-01-02-01` · now: (none) · 0 open, 0 parked" in out
    assert f"bind <MAP_ID> --session-id s-2" in out


def test_bound_session_continues(tmp_path):
    run(tmp_path, "new", "--assistant", "A", "--session-id", "s-3")
    rc, out = run(tmp_path, "start", stdin=hook("s-3", "compact"))
    assert rc == 0
    assert out.startswith("Session map: continuing 2026-01-02-01 (")


def test_bind_command(tmp_path):
    run(tmp_path, "new", "--assistant", "A")
    rc, _ = run(tmp_path, "bind", "2026-01-02-01", "--session-id", "s-4")
    assert rc == 0
    rc, out = run(tmp_path, "start", stdin=hook("s-4"))
    assert out.startswith("Session map: continuing 2026-01-02-01")


def test_start_survives_empty_and_garbage_stdin(tmp_path):
    for stdin in ["", "not json", "[1, 2]"]:
        rc, out = run(tmp_path, "start", stdin=stdin)
        assert rc == 0
        assert out.startswith("Session map: none open.")
        assert "--session-id" not in out


def test_start_hostile_session_id_treated_as_none(tmp_path):
    rc, out = run(tmp_path, "start", stdin=hook("../x"))
    assert rc == 0 and out.startswith("Session map: none open.")
    assert "../x" not in out and "--session-id" not in out


def test_bind_rejects_traversal_and_writes_nothing(tmp_path):
    rc, _ = run(tmp_path, "bind", "../2026-01-02-01", "--session-id", "s")
    assert rc == 2
    assert list(tmp_path.iterdir()) == []


def test_bind_missing_or_closed_map(tmp_path):
    rc, _ = run(tmp_path, "bind", "2026-01-02-09", "--session-id", "s")
    assert rc == 2


def test_items_and_sweep_end_to_end(tmp_path):
    maps = tmp_path / "maps"
    run(maps, "new", "--assistant", "A")
    p = maps / "2026-01-02-01.md"
    p.write_text(p.read_text().replace("## Open\n", "## Open\n- first\n- second\n"))
    rc, out = run(maps, "items")
    lines = out.splitlines()
    assert lines[:2] == ["1. [2026-01-02-01] (Open) first", "2. [2026-01-02-01] (Open) second"]
    fp = lines[2].split(": ", 1)[1]
    inbox = tmp_path / "Inbox.md"
    rc, out = run(maps, "sweep", "--inbox", str(inbox), "--skip", "1", "--expect", fp)
    assert rc == 0 and out.strip() == "swept 1 lines, closed 1 maps"
    assert inbox.read_text() == "- 2026-01-02 09:00 — [map 2026-01-02-01] second\n"
