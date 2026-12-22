"""The staleness check: one line when the bound map is behind the committed work,
silence when it is current, and never a failed turn."""
import json
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "session_map.py"
NOW = "2026-01-02 12:00"


def git(repo, *args, when=None):
    env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid",
               GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.invalid")
    if when:
        env["GIT_COMMITTER_DATE"] = env["GIT_AUTHOR_DATE"] = when
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, env=env)


def run(d, *args, stdin=""):
    r = subprocess.run([sys.executable, str(SCRIPT), "--dir", str(d), "--now", NOW, *args],
                       input=stdin, capture_output=True, text=True)
    return r.returncode, r.stdout


def setup(tmp_path, written="2026-01-02 10:00"):
    """A repo with a maps dir and one map bound to session s-1, last written at `written`."""
    git(tmp_path, "init", "-q")
    maps = tmp_path / "maps"
    maps.mkdir()
    rc, out = run(maps, "new", "--assistant", "A", "--session-id", "s-1")
    path = Path(out.strip())
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-q", "-m", "map started", when="2026-01-02T09:00:00")
    t = datetime.strptime(written, "%Y-%m-%d %H:%M").timestamp()
    os.utime(path, (t, t))
    return maps, path


def commit(repo, msg, when):
    (repo / f"f{abs(hash(msg))}.txt").write_text(msg)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", msg, when=when)


def hook(sid="s-1"):
    return json.dumps({"session_id": sid})


def test_behind_prints_one_line_with_subjects(tmp_path):
    maps, path = setup(tmp_path)
    commit(tmp_path, "tasks: moved", "2026-01-02T10:30:00")
    commit(tmp_path, "daily: log", "2026-01-02T11:00:00")
    rc, out = run(maps, "check", stdin=hook())
    assert rc == 0
    assert out.count("\n") == 1
    assert out.startswith(f"Session map {path.stem} last written 10:00 (120 min ago); 2 commits since:")
    assert "daily: log; tasks: moved" in out and out.rstrip().endswith("Bring it up to date.")


def test_recent_write_is_silent_even_with_commits(tmp_path):
    maps, _ = setup(tmp_path, written="2026-01-02 11:45")
    commit(tmp_path, "tasks: moved", "2026-01-02T11:50:00")
    assert run(maps, "check", stdin=hook()) == (0, "")


def test_old_write_without_commits_is_silent(tmp_path):
    maps, _ = setup(tmp_path)
    assert run(maps, "check", stdin=hook()) == (0, "")


def test_commits_before_the_write_do_not_count(tmp_path):
    maps, _ = setup(tmp_path, written="2026-01-02 10:00")
    commit(tmp_path, "earlier work", "2026-01-02T09:30:00")
    assert run(maps, "check", stdin=hook()) == (0, "")


def test_unbound_or_missing_session_is_silent(tmp_path):
    maps, _ = setup(tmp_path)
    commit(tmp_path, "tasks: moved", "2026-01-02T10:30:00")
    assert run(maps, "check", stdin=hook("other")) == (0, "")
    assert run(maps, "check", stdin="") == (0, "")
    assert run(maps, "check", stdin="not json") == (0, "")


def test_long_lists_are_capped(tmp_path):
    maps, _ = setup(tmp_path)
    for i in range(7):
        commit(tmp_path, f"c{i} " + "x" * 80, f"2026-01-02T10:{10 + i}:00")
    rc, out = run(maps, "check", stdin=hook())
    assert "7 commits since:" in out and "(+2 more)" in out
    assert out.count("…") == 5


def test_not_a_repo_reports_unavailable_and_exits_0(tmp_path):
    maps = tmp_path / "maps"
    maps.mkdir()
    run(maps, "new", "--assistant", "A", "--session-id", "s-1")
    rc, out = run(maps, "check", stdin=hook())
    assert rc == 0 and out.startswith("Session map check: unavailable (")


def test_stale_minutes_option(tmp_path):
    maps, _ = setup(tmp_path, written="2026-01-02 11:45")
    commit(tmp_path, "tasks: moved", "2026-01-02T11:50:00")
    rc, out = run(maps, "check", "--stale-minutes", "10", stdin=hook())
    assert "1 commit since: tasks: moved" in out


def test_start_after_compaction_carries_the_check(tmp_path):
    """start (also run after a compaction) appends the same line for a bound map."""
    maps, path = setup(tmp_path)
    commit(tmp_path, "tasks: moved", "2026-01-02T10:30:00")
    rc, out = run(maps, "start", stdin=json.dumps({"session_id": "s-1", "source": "compact"}))
    assert rc == 0
    first, second = out.strip().split("\n")
    assert first.startswith(f"Session map: continuing {path.stem}")
    assert second.startswith(f"Session map {path.stem} last written 10:00") and "tasks: moved" in second


def test_committing_only_the_map_is_not_work(tmp_path):
    """The usual flow: write the map, then commit it. That commit must not count."""
    maps, path = setup(tmp_path, written="2026-01-02 10:00")
    git(tmp_path, "add", "-A")
    path.write_text(path.read_text() + "\n- done thing\n")
    t = datetime.strptime("2026-01-02 10:00", "%Y-%m-%d %H:%M").timestamp()
    os.utime(path, (t, t))
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-q", "-m", "session map: caught up", when="2026-01-02T10:01:00")
    assert run(maps, "check", stdin=hook()) == (0, "")
    commit(tmp_path, "tasks: real work", "2026-01-02T10:30:00")
    rc, out = run(maps, "check", stdin=hook())
    assert "1 commit since: tasks: real work" in out and "session map" not in out


# --- Uncommitted work counts too ---------------------------------------------------

def put(root, name, when="2026-01-02 11:00", text="x"):
    p = root / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)
    t = datetime.strptime(when, "%Y-%m-%d %H:%M").timestamp()
    os.utime(p, (t, t))
    return p


def test_uncommitted_new_and_edited_files_count(tmp_path):
    maps, _ = setup(tmp_path)
    put(tmp_path, "notes/a b é.md")
    rc, out = run(maps, "check", stdin=hook())
    assert rc == 0 and "1 uncommitted file changed since: notes/a b é.md." in out
    assert "commit since" not in out
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-q", "-m", "old", when="2026-01-02T09:30:00")
    assert run(maps, "check", stdin=hook())[1] == ""
    put(tmp_path, "notes/a b é.md", text="edited")
    assert "1 uncommitted file changed" in run(maps, "check", stdin=hook())[1]


def test_changes_before_the_map_was_written_are_silent(tmp_path):
    maps, _ = setup(tmp_path)
    put(tmp_path, "old.md", when="2026-01-02 09:59")
    assert run(maps, "check", stdin=hook())[1] == ""


def test_a_recently_written_map_is_silent_despite_changes(tmp_path):
    maps, _ = setup(tmp_path, written="2026-01-02 11:45")
    put(tmp_path, "new.md", when="2026-01-02 11:50")
    assert run(maps, "check", stdin=hook())[1] == ""


def test_other_maps_ignored_paths_and_deletions_are_silent(tmp_path):
    maps, _ = setup(tmp_path)
    gone = put(tmp_path, "gone.md")
    git(tmp_path, "add", "gone.md")
    git(tmp_path, "commit", "-q", "-m", "gone", when="2026-01-02T09:30:00")
    gone.unlink()
    put(tmp_path, "maps/other.txt")
    put(tmp_path, "Inbox.md")
    put(tmp_path, "Emails/one.md")
    args = ("check", "--ignore", "Inbox.md", "--ignore", "Emails")
    assert run(maps, *args, stdin=hook())[1] == ""
    assert "2 uncommitted files" in run(maps, "check", stdin=hook())[1]


def test_commits_and_files_share_one_line_and_long_lists_are_cut(tmp_path):
    maps, _ = setup(tmp_path)
    put(tmp_path, "done.md")
    git(tmp_path, "add", "done.md")
    git(tmp_path, "commit", "-q", "-m", "did a thing", when="2026-01-02T11:00:00")
    for i in range(7):
        put(tmp_path, f"n{i}.md", when=f"2026-01-02 11:0{i}")
    out = run(maps, "check", stdin=hook())[1]
    assert out.count("\n") == 1 and "1 commit since: did a thing. 7 uncommitted files" in out
    assert "n6.md, n5.md" in out and "(+2 more)" in out


def test_start_also_ignores_named_paths(tmp_path):
    maps, _ = setup(tmp_path)
    put(tmp_path, "Inbox.md")
    assert "Bring it up to date" in run(maps, "start", stdin=hook())[1]
    assert "Bring it up to date" not in run(maps, "start", "--ignore", "Inbox.md", stdin=hook())[1]
