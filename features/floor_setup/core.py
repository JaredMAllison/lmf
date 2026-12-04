"""Core types shared by every floor_setup step: Result, Runner, Ctx, Step.

Runner is the only place subprocesses are launched (never shell=True), so
tests can swap in RecordingRunner and assert on exactly what would run.
"""
from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from features.floor_setup.config import Config

MUTATING = {
    "enable", "disable", "start", "stop", "restart",
    "daemon-reload", "build", "up", "down", "install",
}


@dataclass
class Result:
    piece: str
    state: str
    why: str = ""


class Runner:
    """Real runner: argv list only, no shell."""

    def run(
        self,
        argv: list[str],
        *,
        cwd: Path | None = None,
        env: dict | None = None,
        input: str | None = None,
        timeout: int = 120,
    ) -> subprocess.CompletedProcess:
        try:
            return subprocess.run(
                argv, cwd=cwd, env=env, input=input, timeout=timeout,
                capture_output=True, text=True, shell=False,
            )
        except FileNotFoundError as e:
            return subprocess.CompletedProcess(argv, 127, "", str(e))
        except subprocess.TimeoutExpired:
            return subprocess.CompletedProcess(argv, 124, "", f"timeout after {timeout}s")


class RecordingRunner(Runner):
    """Records every call; only passthrough commands (by basename) really run."""

    def __init__(
        self,
        passthrough: set[str] | None = None,
        responses: dict[tuple[str, ...], subprocess.CompletedProcess] | None = None,
    ):
        self.passthrough = {"git", "openssl"} if passthrough is None else set(passthrough)
        self.responses = responses or {}
        self.calls: list[list[str]] = []

    def run(self, argv, *, cwd=None, env=None, input=None, timeout=120):
        self.calls.append(list(argv))
        if argv and os.path.basename(argv[0]) in self.passthrough:
            return super().run(argv, cwd=cwd, env=env, input=input, timeout=timeout)
        # Longest matching argv-prefix wins.
        best = None
        for prefix, resp in self.responses.items():
            if tuple(argv[: len(prefix)]) == prefix and (best is None or len(prefix) > len(best[0])):
                best = (prefix, resp)
        if best:
            return best[1]
        return subprocess.CompletedProcess(argv, 0, "", "")

    def mutating_calls(self) -> list[list[str]]:
        return [c for c in self.calls if MUTATING & set(c)]


@dataclass
class Ctx:
    cfg: Config
    home: Path
    runner: Runner
    dry: bool


class Step(Protocol):
    piece: str

    def plan(self, ctx: Ctx) -> Result: ...

    def apply(self, ctx: Ctx) -> Result: ...
