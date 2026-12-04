"""Repo step tests against real bare repos (git is the behaviour under test)."""
import subprocess
from pathlib import Path

import pytest

from features.floor_setup.config import Config, Repo, Secret
from features.floor_setup.core import Ctx, RecordingRunner
from features.floor_setup import repos

TOKEN = "tok-SECRET-123"


def git(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), *args], check=True,
                          capture_output=True, text=True).stdout.strip()


def commit(repo, name, text="x"):
    (Path(repo) / name).write_text(text)
    git(repo, "add", name)
    git(repo, "-c", "user.name=t", "-c", "user.email=t@example.invalid",
        "commit", "-q", "-m", f"add {name}")


@pytest.fixture
def world(tmp_path):
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
    author = tmp_path / "author"
    subprocess.run(["git", "clone", "-q", str(origin), str(author)], check=True, capture_output=True)
    git(author, "checkout", "-q", "-b", "main")
    commit(author, "seed.md")
    git(author, "push", "-q", "origin", "main")
    tok = tmp_path / "secrets" / "git_token"
    tok.parent.mkdir()
    tok.write_text(TOKEN)
    tok.chmod(0o600)
    repo = Repo("vault", str(origin), tmp_path / "clone", "main", "ff-only", "git_token")
    cfg = Config(instance=None, repos=[repo], operators=[], services=[],
                 secrets={"git_token": Secret("git_token", tok)}, backup=None, commit=None)
    ctx = Ctx(cfg, tmp_path, RecordingRunner(), dry=False)
    return {"ctx": ctx, "repo": repo, "author": author, "clone": tmp_path / "clone"}


def step(world):
    return repos.repo_steps(world["ctx"].cfg)[0]


def test_clones_when_absent(world):
    r = step(world).apply(world["ctx"])
    assert r.state == "installed"
    assert git(world["clone"], "rev-parse", "--abbrev-ref", "HEAD") == "main"


def test_second_apply_is_unchanged(world):
    step(world).apply(world["ctx"])
    world["ctx"].runner.calls.clear()
    assert step(world).apply(world["ctx"]).state == "unchanged"
    assert world["ctx"].runner.mutating_calls() == []


def test_plan_absent_would_clone(world):
    assert step(world).plan(world["ctx"]).state.startswith("would change: clone")
    assert not world["clone"].exists()


def test_ff_only_follow_advances_clean_clone(world):
    step(world).apply(world["ctx"])
    commit(world["author"], "new.md")
    git(world["author"], "push", "-q", "origin", "main")
    assert step(world).plan(world["ctx"]).state == "would change: fast-forward 1 commit"
    assert step(world).apply(world["ctx"]).state == "installed"
    assert (world["clone"] / "new.md").exists()


def test_follow_none_does_not_advance(world):
    step(world).apply(world["ctx"])
    commit(world["author"], "new.md")
    git(world["author"], "push", "-q", "origin", "main")
    cfg = world["ctx"].cfg
    cfg.repos[0] = Repo(**{**world["repo"].__dict__, "follow": "none"})
    assert repos.repo_steps(cfg)[0].apply(world["ctx"]).state == "unchanged"
    assert not (world["clone"] / "new.md").exists()


def test_dirty_clone_is_skipped_not_touched(world):
    step(world).apply(world["ctx"])
    commit(world["author"], "new.md")
    git(world["author"], "push", "-q", "origin", "main")
    f = world["clone"] / "seed.md"
    f.write_text("local edit")
    r = step(world).apply(world["ctx"])
    assert r.state == "skipped (dirty tree)"
    assert f.read_text() == "local edit"


def test_other_branch_is_skipped(world):
    step(world).apply(world["ctx"])
    git(world["clone"], "checkout", "-q", "-b", "day")
    assert step(world).apply(world["ctx"]).state == "skipped (on branch day, not main)"


def test_token_never_in_git_config_or_url(world):
    r1 = step(world).apply(world["ctx"])
    r2 = step(world).plan(world["ctx"])
    assert TOKEN not in (world["clone"] / ".git" / "config").read_text()
    assert git(world["clone"], "remote", "get-url", "origin") == world["repo"].url
    for r in (r1, r2):
        assert TOKEN not in r.why and TOKEN not in r.state
    for call in world["ctx"].runner.calls:
        assert TOKEN not in " ".join(call)
    askpass = world["ctx"].home / ".local/share/lmf/askpass.sh"
    assert oct(askpass.stat().st_mode & 0o777) == "0o700"
    assert TOKEN not in askpass.read_text()


def test_askpass_env_points_at_token_file(world):
    env = repos.askpass_env(world["ctx"], world["repo"])
    assert env["GIT_TERMINAL_PROMPT"] == "0"
    out = subprocess.run([env["GIT_ASKPASS"], "Password for 'https://x': "], env=env,
                         capture_output=True, text=True).stdout
    assert out == TOKEN


def test_public_repo_has_no_askpass(world):
    pub = Repo(**{**world["repo"].__dict__, "token_secret": None})
    env = repos.askpass_env(world["ctx"], pub)
    assert "GIT_ASKPASS" not in env and env["GIT_TERMINAL_PROMPT"] == "0"


def test_missing_token_file_is_skipped(world):
    world["ctx"].cfg.secrets["git_token"].path.unlink()
    r = step(world).apply(world["ctx"])
    assert r.state == "skipped (missing secret git_token)"
    assert not world["clone"].exists()


def test_diverged_is_failed_not_merged(world):
    step(world).apply(world["ctx"])
    commit(world["clone"], "local.md")
    commit(world["author"], "remote.md")
    git(world["author"], "push", "-q", "origin", "main")
    head = git(world["clone"], "rev-parse", "HEAD")
    r = step(world).apply(world["ctx"])
    assert r.state.startswith("failed (diverged")
    assert git(world["clone"], "rev-parse", "HEAD") == head


def test_clone_failure_is_failed(world):
    bad = Repo(**{**world["repo"].__dict__, "url": str(world["clone"].parent / "nope.git")})
    cfg = world["ctx"].cfg
    cfg.repos[0] = bad
    assert repos.repo_steps(cfg)[0].apply(world["ctx"]).state.startswith("failed (")


def test_existing_non_repo_dir_fails(world):
    world["clone"].mkdir()
    (world["clone"] / "stuff.txt").write_text("x")
    r = step(world).apply(world["ctx"])
    assert r.state.startswith("failed (") and "not a clone of vault" in r.state


def test_path_inside_other_repo_is_not_treated_as_clone(world, tmp_path):
    outer = world["author"]
    inner = outer / "sub"
    inner.mkdir()
    (inner / "f.txt").write_text("x")
    cfg = world["ctx"].cfg
    cfg.repos[0] = Repo(**{**world["repo"].__dict__, "path": inner})
    world["ctx"].runner.calls.clear()
    r = repos.repo_steps(cfg)[0].apply(world["ctx"])
    assert r.state.startswith("failed (") and "not a clone" in r.state
    assert not any(c[3:4] in (["fetch"], ["merge"]) for c in world["ctx"].runner.calls)


def test_credential_helpers_disabled(world, tmp_path):
    gcfg = tmp_path / "gitconfig"
    gcfg.write_text("[credential]\n\thelper = store\n")
    env = repos.askpass_env(world["ctx"], world["repo"])
    env.update(HOME=str(tmp_path), GIT_CONFIG_GLOBAL=str(gcfg))
    subprocess.run(["git", "credential", "approve"], env=env, text=True, check=True,
                   input=f"protocol=https\nhost=example.invalid\nusername=u\npassword={TOKEN}\n\n")
    assert not (tmp_path / ".git-credentials").exists()
    # sanity: without the override, the store helper does write it
    env2 = {k: v for k, v in env.items() if not k.startswith("GIT_CONFIG_KEY") and k != "GIT_CONFIG_COUNT"}
    subprocess.run(["git", "credential", "approve"], env=env2, text=True, check=True,
                   input="protocol=https\nhost=example.invalid\nusername=u\npassword=zzz\n\n")
    assert (tmp_path / ".git-credentials").exists()


def test_token_wrong_mode_skips_repo_and_is_not_chmodded(world):
    """I1"""
    tok = world["ctx"].cfg.secrets["git_token"].path
    tok.chmod(0o644)
    r = step(world).apply(world["ctx"])
    assert r.state == "skipped (secret git_token mode 644, need 600)"
    assert not world["clone"].exists()
    assert tok.stat().st_mode & 0o777 == 0o644


def test_clone_separates_options_from_positionals(world):
    """M5"""
    step(world).apply(world["ctx"])
    clone = next(c for c in world["ctx"].runner.calls if c[:2] == ["git", "clone"])
    assert clone[clone.index("--") + 1] == world["repo"].url
