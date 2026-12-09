"""floor_setup CLI: install a device's services rootlessly from a TOML config.

Commands: plan (default, changes nothing), apply, check (read-only),
start-writers, stop-writers. Exit: 0 ok, 1 any failed row, 2 config or
preflight error. apply never starts or stops a writer; only start-writers
(with --i-am-the-host) does.
"""
from __future__ import annotations

import argparse
import socket
import sys
from pathlib import Path

from features.floor_setup import (
    backup, containers, preflight, repos, report, spellbook, state, tls, units, venvs)
from features.floor_setup.config import SPELLBOOK_PREFIX, Config, ConfigError, load_config
from features.floor_setup.core import Ctx, Result, Runner

# Preflight rows that make the whole run pointless (toolchain missing).
ROLE_WARNING = "warning (state file unreadable; treated as standby)"
FATAL_PIECES = {"python", "git", "podman", "compose provider", "openssl", "systemctl --user"}


def _blocks_dependents(r: Result) -> bool:
    """Only a failed piece, or one that cannot run at all, blocks what depends on it.

    A dirty tree or a different branch is the normal state of a host's repo
    and must not take its services down.
    """
    return (r.state.startswith("failed")
            or r.state.startswith("skipped (missing secret")
            or r.state.startswith("skipped (secret ")
            or r.state.startswith("skipped (repo not cloned"))


def _crash_reason(e: Exception) -> str:
    """One line naming the exception type; never the content of a file."""
    if isinstance(e, UnicodeDecodeError):
        return "UnicodeDecodeError: file is not valid UTF-8"
    return f"{type(e).__name__}: {' '.join(str(e).split())[:200]}"


def _run(steps: list, ctx: Ctx) -> list[Result]:
    """Run each step; one that raises becomes a failed row, the rest still run."""
    out = []
    for s in steps:
        try:
            out.append(s.plan(ctx) if ctx.dry else s.apply(ctx))
        except Exception as e:  # noqa: BLE001 - the table must always print
            out.append(Result(s.piece, f"failed ({_crash_reason(e)})"))
    return out


def _block_dependents(cfg: Config, blocked: set[str], why: dict[str, str],
                      results: list[Result]) -> None:
    """A repo or venv that cannot be used blocks the services built on it."""
    for r in results:
        kind, _, name = r.piece.partition(" ")
        if kind not in ("repo", "venv") or not _blocks_dependents(r):
            continue
        for s in cfg.services:
            uses_repo = s.repo == name or (s.container and s.container.build_repo == name)
            if kind == "venv" and not s.venv:
                uses_repo = False
            if uses_repo and s.name not in blocked:
                blocked.add(s.name)
                why[s.name] = f"skipped (blocked: {r.piece} {r.state})"


def _reword(rows: list[Result], why: dict[str, str]) -> list[Result]:
    """Name the real cause on rows blocked by a repo/venv rather than by preflight."""
    out = []
    for r in rows:
        name = r.piece.split(" ", 1)[1] if " " in r.piece else ""
        if r.state == "skipped (blocked by preflight)" and name in why:
            r = Result(r.piece, why[name], r.why)
        out.append(r)
    return out


def _plan_after_clone(cfg: Config, earlier: list[Result], res: list[Result]) -> list[Result]:
    """In plan mode a repo still to be cloned is not a failure for its dependants."""
    pending = {r.piece.split(" ", 1)[1] for r in earlier
               if r.piece.startswith("repo ") and r.state.startswith("would change: clone")}
    fixed = []
    for r in res:
        svc = next((s for s in cfg.services if r.piece == f"container {s.name}"), None)
        if (svc and svc.container and svc.container.build_repo in pending
                and r.state.startswith("failed (build repo")):
            r = Result(r.piece, f"would change: build after cloning {svc.container.build_repo}")
        fixed.append(r)
    return fixed


def _backup_is_local(cfg: Config) -> bool:
    b = cfg.backup
    return b is not None and b.target_host in (cfg.instance.host_name, cfg.instance.host_ip)


def pipeline(ctx: Ctx) -> tuple[list[Result], bool]:
    """Run every phase in order. Returns (rows, preflight_fatal)."""
    cfg = ctx.cfg
    rows, blocked = preflight.run(ctx)
    out = list(rows)
    if any(r.piece in FATAL_PIECES and r.state.startswith("failed") for r in rows):
        return out, True
    if state.role_unreadable(ctx.home):
        out.append(Result("role", ROLE_WARNING))
    why: dict[str, str] = {}
    tls_failed = False
    for build in (
        lambda: repos.repo_steps(cfg),
        lambda: venvs.venv_steps(cfg),
        lambda: tls.tls_steps(cfg),
    ):
        res = _run(build(), ctx)
        out += res
        _block_dependents(cfg, blocked, why, res)
        tls_failed = tls_failed or any(r.piece == "tls" and r.state.startswith("failed") for r in res)
    res = _run(spellbook.spellbook_steps(cfg), ctx)
    out += res
    for r in res:
        if _blocks_dependents(r):   # no ttyd or no socket folder: the Spellbook units cannot run
            for o in cfg.operators:
                n = SPELLBOOK_PREFIX + o.name
                if o.spellbook and n not in blocked:
                    blocked.add(n)
                    why[n] = f"skipped (blocked: {r.piece} {r.state})"
    out += _reword(_run(units.unit_steps(cfg, blocked), ctx), why)
    res = _run(containers.container_steps(cfg, blocked, tls_failed), ctx)
    if ctx.dry:
        res = _plan_after_clone(cfg, out, res)
    out += _reword(res, why)
    if _backup_is_local(cfg):
        out.append(Result("backup", "failed (backup target is this host)"))
    else:
        out += _run(backup.backup_steps(cfg), ctx)
    return out, False


def _probe(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=1):
            return True
    except OSError:
        return False


def check(ctx: Ctx) -> tuple[list[Result], bool]:
    """Read-only: no mutating calls, no file writes."""
    cfg = ctx.cfg
    rows, _ = preflight.run(ctx)
    out = list(rows)
    if any(r.piece in FATAL_PIECES and r.state.startswith("failed") for r in rows):
        return out, True
    out += units.check_units(ctx)
    out += containers.check_podman(ctx)
    env = containers.env(ctx)
    proj = containers.project(cfg)
    for s in cfg.services:
        if s.kind != "container" or s.cls != "standby":
            continue
        r = ctx.runner.run([*containers.compose_cmd(ctx), "-p", proj, "ps"], env=env)
        up = any(s.name in l and ("Up" in l or "running" in l) for l in r.stdout.splitlines())
        if r.returncode != 0:
            out.append(Result(f"container {s.name}", f"failed (compose ps rc {r.returncode})"))
        elif up:
            out.append(Result(f"container {s.name}", "running"))
        else:
            out.append(Result(f"container {s.name}", "failed (container not running)"))
    # Probe only ports that should answer: a writer's port is closed by design
    # unless this host is the host. A container's own port is published, so it
    # is probed too, as is each operator front's tls_port.
    role = state.read_role(ctx.home)
    ports = [(f"port {s.port}", s.port) for s in cfg.services
             if s.port is not None and (s.cls != "writer" or role == "host")]
    ports += [(f"port {o.tls_port}", o.tls_port) for o in cfg.operators]
    for piece, port in ports:
        out.append(Result(piece, "running") if _probe(port)
                   else Result(piece, f"failed (port {port} not answering)"))
    if _backup_is_local(cfg):
        out.append(Result("backup", "failed (backup target is this host)"))
    else:
        out.append(backup.check_backup(ctx))
    if state.role_unreadable(ctx.home):
        out.append(Result("role", ROLE_WARNING))
    else:
        out.append(Result("role", "installed", role))
    return out, False


def main(argv: list[str] | None = None, *, runner: Runner | None = None,
         home: Path | None = None) -> int:
    p = argparse.ArgumentParser(prog="floor_setup", description=__doc__)
    p.add_argument("command", nargs="?", default="plan",
                   choices=["plan", "apply", "check", "start-writers", "stop-writers"])
    p.add_argument("--config", required=True, help="path to the instance TOML")
    p.add_argument("--i-am-the-host", action="store_true",
                   help="start-writers only: confirm no other host runs writers")
    try:
        args = p.parse_args(argv)
    except SystemExit as e:
        return 2 if e.code else 0
    home = Path.home() if home is None else home
    try:
        cfg = load_config(Path(args.config), home)
    except (ConfigError, OSError) as e:
        print(f"config error: {e}", file=sys.stderr)
        return 2
    ctx = Ctx(cfg, home, runner or Runner(), dry=args.command in ("plan", "check"))
    fatal = False
    if args.command in ("plan", "apply"):
        rows, fatal = pipeline(ctx)
    elif args.command == "check":
        rows, fatal = check(ctx)
    elif args.command == "start-writers":
        rows = units.start_writers(ctx, i_am_the_host=args.i_am_the_host)
    else:
        unreadable = state.role_unreadable(home)  # stop-writers rewrites the file
        rows = units.stop_writers(ctx)
        if unreadable:
            rows.append(Result("role", ROLE_WARNING))
    print(report.render(rows))
    if fatal:
        print("preflight error: required tooling is missing", file=sys.stderr)
        return 2
    return 1 if report.any_failed(rows) else 0


if __name__ == "__main__":
    sys.exit(main())
