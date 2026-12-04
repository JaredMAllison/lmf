"""Preflight checks: toolchain, host health, secrets, ports.

Returns result rows plus the set of service names that must be blocked
(missing/bad secret, port taken). Never modifies anything: a secret with
the wrong mode is reported, not chmodded.
"""
from __future__ import annotations

import os
import shutil
import socket
import sys

from features.floor_setup.core import Ctx, Result

MIN_DISK = 2 * 1024**3
MIN_MEM_KB = 1 * 1024 * 1024


def _tool_row(ctx: Ctx, piece: str, argv: list[str]) -> Result:
    r = ctx.runner.run(argv)
    if r.returncode != 0:
        return Result(piece, f"failed ({argv[0]} not usable, rc {r.returncode})")
    return Result(piece, "installed")


def _mem_available_kb() -> int | None:
    try:
        for line in open("/proc/meminfo"):
            if line.startswith("MemAvailable:"):
                return int(line.split()[1])
    except OSError:
        pass
    return None


def _port_free(port: int) -> bool:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind(("0.0.0.0", port))
        return True
    except OSError:
        return False
    finally:
        s.close()


def _owned_by_floor(ctx: Ctx, svc) -> bool:
    """True when the service's own unit/container is what holds its port."""
    from features.floor_setup import containers, units  # lazy: units imports preflight

    if svc.kind == "container":
        proj = containers.project(ctx.cfg)
        r = ctx.runner.run(["podman", "ps", "--format", "{{.Names}}"])
        return r.returncode == 0 and any(
            n.startswith((f"{proj}_{svc.name}_", f"{proj}-{svc.name}-"))
            for n in r.stdout.split())
    unit = units._base(ctx.cfg, svc) + ".service"
    r = ctx.runner.run(["systemctl", "--user", "show", "-p", "MainPID", unit])
    if r.returncode != 0:
        return False
    pid = r.stdout.strip().partition("=")[2]
    return pid.isdigit() and int(pid) > 0


def secret_problem(cfg, name: str) -> str | None:
    """Why a secret cannot be used (missing, or mode other than 600), else None.

    Used by every step that consumes a secret, so a 644 htpasswd or git token
    is refused exactly like a 644 service secret. Never chmods, never reads.
    """
    sec = cfg.secrets.get(name)
    if sec is None or not sec.path.exists():
        return f"missing secret {name}"
    mode = sec.path.stat().st_mode & 0o777
    return None if mode == 0o600 else f"secret {name} mode {mode:o}, need 600"


def run(ctx: Ctx) -> tuple[list[Result], set[str]]:
    rows: list[Result] = []
    blocked: set[str] = set()

    v = sys.version_info
    if v >= (3, 11):
        rows.append(Result("python", "installed", f"{v.major}.{v.minor}.{v.micro}"))
    else:
        rows.append(Result("python", f"failed (need 3.11+, have {v.major}.{v.minor})"))

    rows.append(_tool_row(ctx, "git", ["git", "--version"]))
    podman = _tool_row(ctx, "podman", ["podman", "--version"])
    rows.append(podman)
    compose = _tool_row(ctx, "docker-compose", ["docker-compose", "--version"])
    if compose.state != "installed":
        alt = ctx.runner.run(["podman", "compose", "--version"])
        compose = (Result("compose provider", "installed", "podman compose") if alt.returncode == 0
                   else Result("compose provider", compose.state))
    else:
        compose = Result("compose provider", "installed", "docker-compose")
    rows.append(compose)
    rows.append(_tool_row(ctx, "openssl", ["openssl", "version"]))
    rows.append(_tool_row(ctx, "systemctl --user", ["systemctl", "--user", "--version"]))

    user = os.environ.get("USER", "")
    linger = ctx.runner.run(["loginctl", "show-user", user, "-p", "Linger"])
    if "Linger=yes" not in linger.stdout:
        rows.append(Result("linger", "warning (linger not enabled)"))
    else:
        rows.append(Result("linger", "installed"))

    free = shutil.disk_usage(ctx.home).free
    if free < MIN_DISK:
        rows.append(Result("disk", "warning (under 2 GiB free)"))
    else:
        rows.append(Result("disk", "installed"))
    mem = _mem_available_kb()
    if mem is not None and mem < MIN_MEM_KB:
        rows.append(Result("memory", "warning (under 1 GiB available)"))
    else:
        rows.append(Result("memory", "installed"))

    masked = ctx.runner.run(["systemctl", "is-enabled", "sleep.target", "suspend.target"])
    if masked.stdout.split() != ["masked", "masked"]:
        rows.append(Result("sleep-masked", "warning (sleep/suspend targets not masked)"))
    else:
        rows.append(Result("sleep-masked", "installed"))

    # Secrets: present and mode 600, checked once per name.
    secret_state = {name: secret_problem(ctx.cfg, name) for name in ctx.cfg.secrets}

    for svc in ctx.cfg.services:
        needed = list(svc.secrets)
        if svc.env_file_secret:
            needed.append(svc.env_file_secret)
        reasons = []
        for name in needed:
            msg = secret_state.get(name)
            if msg:
                reasons.append(msg)
        # Port is checked independently so every reason is visible.
        if svc.port is not None and not _port_free(svc.port) and not _owned_by_floor(ctx, svc):
            reasons.append(f"port {svc.port} in use")
        if reasons:
            rows.append(Result(svc.name, f"skipped ({'; '.join(dict.fromkeys(reasons))})"))
            blocked.add(svc.name)

    # Secrets referenced by something other than a service (operator htpasswd,
    # repo token, backup password): each problem gets one row, and the step
    # that consumes the secret skips itself with the same reason.
    others: dict[str, str] = {}
    for op in ctx.cfg.operators:
        others.setdefault(op.htpasswd_secret, f"operator {op.name}")
    for repo in ctx.cfg.repos:
        if repo.token_secret:
            others.setdefault(repo.token_secret, f"repo {repo.name}")
    if ctx.cfg.backup is not None:
        others.setdefault(ctx.cfg.backup.password_secret, "backup")
    for name, who in others.items():
        msg = secret_state.get(name)
        if msg:
            rows.append(Result(f"secret {name}", f"skipped ({msg})", f"needed by {who}"))

    return rows, blocked
