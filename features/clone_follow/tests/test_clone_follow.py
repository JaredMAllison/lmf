"""Integration tests for clone_follow, run against real git repositories.

Each test builds a small world in a temp dir:
  origin.git  a bare remote (stands in for GitHub)
  host/       the service host's clone (the machine that runs the services); commits to main and pushes
  author/     the authoring clone (the machine people write on); usually on a day branch

Real git is used on purpose: the behaviour under test IS git's ref handling, so mocking it
would test nothing.
"""
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "clone_follow.py"


def git(cwd, *args):
    return subprocess.run(
        ["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


def commit(repo, name, text="x"):
    (Path(repo) / name).write_text(text)
    git(repo, "add", name)
    git(repo, "commit", "-q", "-m", f"add {name}")


def follow(clone, *extra):
    return subprocess.run(
        [sys.executable, "-I", str(SCRIPT), "--clone", str(clone), *extra],
        capture_output=True, text=True,
    )


@pytest.fixture
def world(tmp_path):
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
    host = tmp_path / "host"
    subprocess.run(["git", "clone", "-q", str(origin), str(host)], check=True, capture_output=True)
    for repo_cfg in (("user.name", "t"), ("user.email", "t@example.invalid")):
        git(host, "config", *repo_cfg)
    git(host, "checkout", "-q", "-b", "main")
    commit(host, "seed.md")
    git(host, "push", "-q", "origin", "main")
    author = tmp_path / "author"
    subprocess.run(["git", "clone", "-q", str(origin), str(author)], check=True, capture_output=True)
    for repo_cfg in (("user.name", "t"), ("user.email", "t@example.invalid")):
        git(author, "config", *repo_cfg)
    git(author, "checkout", "-q", "-b", "vault/day")
    return {"origin": origin, "host": host, "author": author}


def host_pushes(world, name):
    commit(world["host"], name)
    git(world["host"], "push", "-q", "origin", "main")
    return git(world["host"], "rev-parse", "HEAD")


def test_fast_forwards_main_while_on_day_branch(world):
    """Happy path: the host pushed; the authoring clone's main moves to match."""
    new = host_pushes(world, "service-write.md")
    r = follow(world["author"])
    assert r.returncode == 0, r.stderr
    assert "updated" in r.stdout
    assert git(world["author"], "rev-parse", "main") == new


def test_never_touches_working_tree_or_day_branch(world):
    """The whole point of the main-ref-only choice: open files and the day branch are left alone."""
    commit(world["author"], "note.md", "day work")
    (world["author"] / "note.md").write_text("unsaved edit")  # dirty tree
    day_before = git(world["author"], "rev-parse", "HEAD")
    host_pushes(world, "service-write.md")
    assert follow(world["author"]).returncode == 0
    assert git(world["author"], "rev-parse", "HEAD") == day_before
    assert git(world["author"], "branch", "--show-current") == "vault/day"
    assert (world["author"] / "note.md").read_text() == "unsaved edit"
    assert not (world["author"] / "service-write.md").exists()


def test_already_current_is_quiet_success(world):
    r = follow(world["author"])
    assert r.returncode == 0
    assert "current" in r.stdout


def test_local_main_ahead_is_left_alone(world):
    """Unpushed local commits on main are not lost and not an error: nothing to pull."""
    git(world["author"], "checkout", "-q", "main")
    commit(world["author"], "local.md")
    local = git(world["author"], "rev-parse", "main")
    git(world["author"], "checkout", "-q", "vault/day")
    r = follow(world["author"])
    assert r.returncode == 0
    assert "ahead" in r.stdout
    assert git(world["author"], "rev-parse", "main") == local


def test_diverged_fails_loudly_and_changes_nothing(world):
    """Failure mode: both sides committed to main. Never merge silently (marlin-adr-043)."""
    git(world["author"], "checkout", "-q", "main")
    commit(world["author"], "local.md")
    local = git(world["author"], "rev-parse", "main")
    git(world["author"], "checkout", "-q", "vault/day")
    host_pushes(world, "service-write.md")
    r = follow(world["author"])
    assert r.returncode == 1
    assert "diverged" in r.stdout + r.stderr
    assert git(world["author"], "rev-parse", "main") == local


def test_skips_when_main_is_checked_out(world):
    """Moving main while it is checked out would desync the working tree, so skip and say so."""
    git(world["author"], "checkout", "-q", "main")
    before = git(world["author"], "rev-parse", "main")
    host_pushes(world, "service-write.md")
    r = follow(world["author"])
    assert r.returncode == 0
    assert "checked out" in r.stdout
    assert git(world["author"], "rev-parse", "main") == before
    assert not (world["author"] / "service-write.md").exists()


def test_skips_when_main_is_checked_out_in_another_worktree(world, tmp_path):
    """Same guard, for a linked worktree that holds main."""
    git(world["author"], "worktree", "add", "-q", str(tmp_path / "wt"), "main")
    before = git(world["author"], "rev-parse", "main")
    host_pushes(world, "service-write.md")
    r = follow(world["author"])
    assert r.returncode == 0
    assert "checked out" in r.stdout
    assert git(world["author"], "rev-parse", "main") == before


def test_unreachable_remote_exits_2(world):
    """Offline or bad credentials: report and exit non-zero; never prompt, never hang."""
    git(world["author"], "remote", "set-url", "origin", str(world["origin"]) + "-missing")
    r = follow(world["author"])
    assert r.returncode == 2
    assert "fetch failed" in r.stdout + r.stderr


def test_not_a_repository_exits_2(tmp_path):
    r = follow(tmp_path)
    assert r.returncode == 2


def test_rejects_invalid_branch_name(world):
    """Input validation at the boundary: a ref name is passed to git, so it must be a real one."""
    r = follow(world["author"], "--branch", "main..evil")
    assert r.returncode == 2
    assert "invalid" in r.stdout + r.stderr
