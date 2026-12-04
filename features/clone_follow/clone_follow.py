#!/usr/bin/env python3
"""clone_follow: keep an authoring clone's main in step with the service host.

Fetches one branch (default `main`) from the remote and fast-forwards the LOCAL ref only.
It never touches the working tree, the checked-out branch, or open files. The day branch
takes main in at the instance's own merge point (e.g. day close).

Exit codes:
  0  updated, already current, local ahead, or skipped because the branch is checked out
  1  diverged: both sides have commits; a person must reconcile (never merged silently)
  2  could not run: bad input, not a repository, or the fetch failed
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys

FETCH_TIMEOUT_S = 60

# Never wait on a credential or ssh prompt: a timer has no one to answer it.
GIT_ENV = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_SSH_COMMAND": "ssh -o BatchMode=yes"}


class Abort(Exception):
    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code = code


def git(clone: str, *args: str, timeout: int | None = None) -> subprocess.CompletedProcess:
    """Run git in the clone. Arguments go as a list, never through a shell."""
    return subprocess.run(
        ["git", "-C", clone, *args],
        capture_output=True, text=True, env=GIT_ENV, timeout=timeout,
    )


def rev(clone: str, ref: str) -> str | None:
    r = git(clone, "rev-parse", "--verify", "--quiet", ref + "^{commit}")
    return r.stdout.strip() if r.returncode == 0 else None


def is_ancestor(clone: str, a: str, b: str) -> bool:
    return git(clone, "merge-base", "--is-ancestor", a, b).returncode == 0


def checked_out_anywhere(clone: str, branch: str) -> bool:
    """True if any worktree of this repository has the branch checked out."""
    r = git(clone, "worktree", "list", "--porcelain")
    return f"branch refs/heads/{branch}" in r.stdout.splitlines()


def validate(clone: str, remote: str, branch: str) -> None:
    if git(clone, "check-ref-format", "--branch", branch).returncode != 0:
        raise Abort(2, f"invalid branch name: {branch!r}")
    if git(clone, "rev-parse", "--git-dir").returncode != 0:
        raise Abort(2, f"not a git repository: {clone}")
    if git(clone, "remote", "get-url", remote).returncode != 0:
        raise Abort(2, f"no such remote: {remote!r}")


def follow(clone: str, remote: str, branch: str) -> tuple[int, str]:
    """Decide and act. Returns (exit code, one-line report)."""
    validate(clone, remote, branch)

    try:
        f = git(clone, "fetch", "--quiet", remote, branch, timeout=FETCH_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        raise Abort(2, f"fetch failed: timed out after {FETCH_TIMEOUT_S}s")
    if f.returncode != 0:
        raise Abort(2, f"fetch failed: {f.stderr.strip().splitlines()[-1] if f.stderr.strip() else 'unknown error'}")

    local = rev(clone, f"refs/heads/{branch}")
    upstream = rev(clone, f"refs/remotes/{remote}/{branch}")
    if upstream is None:
        raise Abort(2, f"fetch failed: {remote}/{branch} not found after fetch")
    if local is None:
        raise Abort(2, f"no local branch {branch!r} to follow")

    if local == upstream:
        return 0, f"current: {branch} at {local[:7]}"
    if is_ancestor(clone, upstream, local):
        return 0, f"ahead: local {branch} has unpushed commits; nothing to pull"
    if not is_ancestor(clone, local, upstream):
        return 1, (f"diverged: local {branch} {local[:7]} and {remote}/{branch} {upstream[:7]} "
                   f"both have commits; reconcile by hand")

    behind = git(clone, "rev-list", "--count", f"{local}..{upstream}").stdout.strip()
    if checked_out_anywhere(clone, branch):
        return 0, (f"skipped: {branch} is checked out, so moving it would desync the working tree; "
                   f"{behind} commit(s) waiting on {remote}/{branch}")

    # Compare-and-swap: only moves the ref if it still points where we read it.
    u = git(clone, "update-ref", "-m", f"clone_follow: fast-forward from {remote}/{branch}",
            f"refs/heads/{branch}", upstream, local)
    if u.returncode != 0:
        raise Abort(2, f"update failed: {u.stderr.strip()}")
    return 0, f"updated: {branch} {local[:7]} -> {upstream[:7]} ({behind} commit(s))"


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--clone", required=True, help="path to the authoring clone")
    p.add_argument("--remote", default="origin")
    p.add_argument("--branch", default="main")
    a = p.parse_args(argv)
    try:
        code, msg = follow(os.path.abspath(a.clone), a.remote, a.branch)
    except Abort as e:
        print(str(e), file=sys.stderr)
        return e.code
    print(msg)
    return code


if __name__ == "__main__":
    sys.exit(main())
