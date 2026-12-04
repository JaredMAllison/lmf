"""Per-repo virtualenvs for native services.

The venv is created in-process with stdlib `venv` (no root, no system pip);
the requirements install goes through the runner. A stamp file holding the
sha256 of requirements.txt is written only after pip succeeds, so a failed
install is retried on the next apply and an unchanged file is never reinstalled.
"""
from __future__ import annotations

import hashlib
import venv
from pathlib import Path

from features.floor_setup.config import Config
from features.floor_setup.core import Ctx, Result

STAMP = ".lmf-req.sha256"
OK_MARKER = ".lmf-venv-ok"  # written only after venv.create (incl. ensurepip) succeeds


def venv_dir(ctx: Ctx, repo_name: str) -> Path:
    return ctx.home / ".local" / "share" / "lmf" / "venvs" / repo_name


def venv_python(ctx: Ctx, repo_name: str) -> Path:
    return venv_dir(ctx, repo_name) / "bin" / "python"


class VenvStep:
    def __init__(self, repo_name: str):
        self.repo_name = repo_name
        self.piece = f"venv {repo_name}"

    def _evaluate(self, ctx: Ctx, apply: bool) -> Result:
        repo = next((r for r in ctx.cfg.repos if r.name == self.repo_name), None)
        if repo is None:
            return Result(self.piece, f"failed (unknown repo {self.repo_name})")
        if not repo.path.is_dir():
            return Result(self.piece, "skipped (repo not cloned)")

        vdir, py = venv_dir(ctx, self.repo_name), venv_python(ctx, self.repo_name)
        req = repo.path / "requirements.txt"
        digest = hashlib.sha256(req.read_bytes()).hexdigest() if req.is_file() else None
        stamp = vdir / STAMP
        need_venv = not py.exists() or not (vdir / OK_MARKER).is_file()
        need_pip = digest is not None and (
            need_venv or not stamp.is_file() or stamp.read_text().strip() != digest
        )
        if not need_venv and not need_pip:
            return Result(self.piece, "unchanged")
        if not apply:
            what = ["create venv"] if need_venv else []
            if need_pip:
                what.append("install requirements")
            return Result(self.piece, "would change: " + " + ".join(what))

        if need_venv:
            vdir.parent.mkdir(parents=True, exist_ok=True)
            try:
                venv.create(vdir, with_pip=True, clear=vdir.exists())
                (vdir / OK_MARKER).write_text("ok\n")
            except Exception as e:  # ensurepip missing, disk, perms
                return Result(self.piece, f"failed (create venv: {str(e)[:200]})")
        if need_pip:
            r = ctx.runner.run([str(py), "-m", "pip", "install", "-r", str(req)])
            if r.returncode != 0:
                tail = (r.stderr.strip().splitlines() or ["rc %d" % r.returncode])[-1][:200]
                return Result(self.piece, f"failed (pip install: {tail})")
            stamp.write_text(digest + "\n")
        return Result(self.piece, "installed")

    def plan(self, ctx: Ctx) -> Result:
        return self._evaluate(ctx, apply=False)

    def apply(self, ctx: Ctx) -> Result:
        return self._evaluate(ctx, apply=True)


def venv_steps(cfg: Config) -> list[VenvStep]:
    names: list[str] = []
    for s in cfg.services:
        if s.venv and s.repo and s.repo not in names:
            names.append(s.repo)
    return [VenvStep(n) for n in names]
