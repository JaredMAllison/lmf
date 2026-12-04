"""Clone and fast-forward the instance's git repos.

The read token is never put in argv, the remote URL or .git/config: git is
pointed at an askpass helper which reads the token file when git asks.
Only `merge --ff-only` is ever used; no reset, stash or force.
"""
from __future__ import annotations

import os
import shutil
from pathlib import Path

from features.floor_setup import preflight
from features.floor_setup.config import Config, Repo
from features.floor_setup.core import Ctx, Result

_TEMPLATE = Path(__file__).resolve().parent / "templates" / "askpass.sh"


def _askpass_path(ctx: Ctx) -> Path:
    return ctx.home / ".local" / "share" / "lmf" / "askpass.sh"


def _render_askpass(ctx: Ctx) -> Path:
    dest = _askpass_path(ctx)
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(_TEMPLATE, dest)
    dest.chmod(0o700)
    return dest


def askpass_env(ctx: Ctx, repo: Repo) -> dict:
    """Env for git: no prompting, plus askpass for private repos."""
    # An empty credential.helper resets the list, so git never saves the token.
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0",
           "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "credential.helper",
           "GIT_CONFIG_VALUE_0": ""}
    if repo.token_secret:
        env["GIT_ASKPASS"] = str(_render_askpass(ctx))
        env["LMF_TOKEN_FILE"] = str(ctx.cfg.secrets[repo.token_secret].path)
    return env


class RepoStep:
    def __init__(self, repo: Repo):
        self.repo = repo
        self.piece = f"repo {repo.name}"

    def _git(self, ctx, env, *args):
        return ctx.runner.run(["git", "-C", str(self.repo.path), *args], env=env)

    def _evaluate(self, ctx: Ctx, apply: bool) -> Result:
        repo = self.repo
        if repo.token_secret:
            problem = preflight.secret_problem(ctx.cfg, repo.token_secret)
            if problem:
                return Result(self.piece, f"skipped ({problem})")
        env = askpass_env(ctx, repo)

        if not repo.path.exists() or (repo.path.is_dir() and not any(repo.path.iterdir())):
            if not apply:
                return Result(self.piece, f"would change: clone {repo.url} ({repo.branch})")
            repo.path.parent.mkdir(parents=True, exist_ok=True)
            r = ctx.runner.run(["git", "clone", "--branch", repo.branch, "--", repo.url, str(repo.path)], env=env)
            if r.returncode != 0:
                return Result(self.piece, f"failed (clone: {r.stderr.strip()[:200]})")
            return Result(self.piece, "installed", f"cloned {repo.branch}")

        top = self._git(ctx, env, "rev-parse", "--show-toplevel")
        if top.returncode != 0 or Path(top.stdout.strip()).resolve() != repo.path.resolve():
            return Result(self.piece, f"failed ({repo.path} exists but is not a clone of {repo.name})")
        if repo.follow == "none":
            return Result(self.piece, "unchanged")

        head = self._git(ctx, env, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
        if head != repo.branch:
            return Result(self.piece, f"skipped (on branch {head}, not {repo.branch})")
        if self._git(ctx, env, "status", "--porcelain", "--untracked-files=no").stdout.strip():
            return Result(self.piece, "skipped (dirty tree)")

        f = self._git(ctx, env, "fetch", "origin", repo.branch)
        if f.returncode != 0:
            return Result(self.piece, f"failed (fetch: {f.stderr.strip()[:200]})")
        counts = self._git(ctx, env, "rev-list", "--left-right", "--count", f"HEAD...origin/{repo.branch}")
        if counts.returncode != 0:
            return Result(self.piece, f"failed (compare: {counts.stderr.strip()[:200]})")
        ahead, behind = (int(x) for x in counts.stdout.split())
        if behind == 0:
            return Result(self.piece, "unchanged")
        if ahead:
            return Result(self.piece, f"failed (diverged: {ahead} local, {behind} upstream; not merging)")
        noun = "commit" if behind == 1 else "commits"
        if not apply:
            return Result(self.piece, f"would change: fast-forward {behind} {noun}")
        m = self._git(ctx, env, "merge", "--ff-only", f"origin/{repo.branch}")
        if m.returncode != 0:
            return Result(self.piece, f"failed (fast-forward: {m.stderr.strip()[:200]})")
        return Result(self.piece, "installed", f"fast-forwarded {behind} {noun}")

    def plan(self, ctx: Ctx) -> Result:
        return self._evaluate(ctx, apply=False)

    def apply(self, ctx: Ctx) -> Result:
        return self._evaluate(ctx, apply=True)


def repo_steps(cfg: Config) -> list[RepoStep]:
    return [RepoStep(r) for r in cfg.repos]
