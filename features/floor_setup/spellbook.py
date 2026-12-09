"""Spellbook: each operator's writable terminal (ttyd), reachable only through their TLS front.

ttyd is an unauthenticated shell, so it never listens on TCP. It binds a UNIX socket under
~/.local/state/lmf/spellbook/ (folder mode 700). The operator's nginx front mounts that folder
and proxies /spellbook/ to the socket behind its TLS + basic auth. The ttyd unit itself is an
ordinary standby service synthesized by config (`spellbook-<operator>`), so units.py writes,
starts and checks it like any other.

This module installs the pinned ttyd binary (sha256-checked, like restic) and creates the
socket folder. The cockpit is told where Spellbook lives with its own env
(`SPELLBOOK_PATH = "/spellbook/"`, cockpit PR #23); that stays in the instance config.
"""
from __future__ import annotations

import hashlib
import os
import platform
import tempfile
from pathlib import Path

from features.floor_setup.backup import _write_atomic
from features.floor_setup.config import Config, spellbook_socket_dir, ttyd_bin
from features.floor_setup.core import Ctx, Result

ARCHES = {"x86_64": "x86_64", "aarch64": "aarch64"}


class TtydStep:
    piece = "ttyd"

    def _wanted(self, ctx: Ctx) -> str:
        sb = ctx.cfg.spellbook
        return f"{sb.ttyd_version} {sb.ttyd_sha256}"

    def _stamp(self, ctx: Ctx) -> Path:
        return ctx.home / ".local" / "share" / "lmf" / "ttyd.stamp"

    def _current(self, ctx: Ctx) -> bool:
        s = self._stamp(ctx)
        return ttyd_bin(ctx.home).is_file() and s.is_file() and s.read_text().strip() == self._wanted(ctx)

    def _arch(self) -> str | None:
        return ARCHES.get(platform.machine())

    def plan(self, ctx: Ctx) -> Result:
        if self._arch() is None:
            return Result(self.piece, f"failed (unsupported arch {platform.machine()})")
        if self._current(ctx):
            return Result(self.piece, "unchanged")
        return Result(self.piece, f"would change: install ttyd {ctx.cfg.spellbook.ttyd_version}")

    def apply(self, ctx: Ctx) -> Result:
        arch = self._arch()
        if arch is None:
            return Result(self.piece, f"failed (unsupported arch {platform.machine()})")
        if self._current(ctx):
            return Result(self.piece, "unchanged")
        sb = ctx.cfg.spellbook
        url = f"https://github.com/tsl0922/ttyd/releases/download/{sb.ttyd_version}/ttyd.{arch}"
        with tempfile.TemporaryDirectory() as scratch:
            dest = Path(scratch) / "ttyd"
            r = ctx.runner.run(["curl", "--fail", "-L", "-o", str(dest), url])
            if r.returncode != 0:
                return Result(self.piece, f"failed (download rc {r.returncode})")
            if not dest.is_file():
                return Result(self.piece, "failed (download produced no file)")
            blob = dest.read_bytes()
        if hashlib.sha256(blob).hexdigest() != sb.ttyd_sha256:
            return Result(self.piece, "failed (checksum)")
        _write_atomic(ttyd_bin(ctx.home), blob, 0o755)
        _write_atomic(self._stamp(ctx), (self._wanted(ctx) + "\n").encode(), 0o644)
        return Result(self.piece, "installed")


class SocketDirStep:
    """The folder ttyd's sockets live in: owner-only, so nothing but this user (and its
    rootless containers) can reach a shell."""
    piece = "spellbook sockets"

    def _go(self, ctx: Ctx, apply: bool) -> Result:
        d = spellbook_socket_dir(ctx.home)
        if d.is_dir() and (d.stat().st_mode & 0o777) == 0o700:
            return Result(self.piece, "unchanged")
        if not apply:
            return Result(self.piece, f"would change: create {d} (700)")
        d.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(d, 0o700)
        return Result(self.piece, "installed")

    def plan(self, ctx: Ctx) -> Result:
        return self._go(ctx, False)

    def apply(self, ctx: Ctx) -> Result:
        return self._go(ctx, True)


def spellbook_steps(cfg: Config) -> list:
    if not any(o.spellbook for o in cfg.operators):
        return []
    return [TtydStep(), SocketDirStep()]
