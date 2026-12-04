"""Systemd user units, with the single-writer gate.

Safety rule (marlin-adr-042): services classed `writer` are never started,
stopped, enabled or disabled by `apply`. Only start_writers / stop_writers
touch them, and start_writers refuses without explicit confirmation and
a configured commit path. Standby services are enabled and started by apply.

`apply` is three phases so there is exactly one daemon-reload, and only when
a unit file changed: write files, reload, activate. Phases share a small
state object created per unit_steps() call.
"""
from __future__ import annotations

import shlex
from pathlib import Path
from string import Template

from features.floor_setup.config import Config, Service
from features.floor_setup.core import Ctx, Result
from features.floor_setup.state import read_role, write_role
from features.floor_setup.venvs import venv_python

TEMPLATES = Path(__file__).parent / "templates" / "systemd"
PYTHONS = {"python", "python3"}


def unit_dir(home: Path) -> Path:
    return home / ".config" / "systemd" / "user"


def _systemctl(ctx: Ctx, *args: str):
    return ctx.runner.run(["systemctl", "--user", *args])


def _base(cfg: Config, s: Service) -> str:
    return f"lmf-{cfg.instance.name}-{s.name}"


def _activate_unit(cfg: Config, s: Service) -> str:
    """The unit that gets enabled/started: the .timer for timers."""
    return _base(cfg, s) + (".timer" if s.kind == "timer" else ".service")


def _managed(cfg: Config) -> list[Service]:
    return [s for s in cfg.services if s.kind in ("unit", "timer")]


def _q(arg: str) -> str:
    arg = arg.replace("%", "%%").replace("$", "$$")
    if arg and not any(c in arg for c in ' \t"\'\\'):
        return arg
    return '"' + arg.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _exec_start(ctx: Ctx, s: Service) -> str:
    argv = shlex.split(s.command)
    if not argv:
        raise ValueError("empty command")
    if s.venv and s.repo and argv[0] in PYTHONS:
        argv[0] = str(venv_python(ctx, s.repo))
    return " ".join(_q(a) for a in argv)


def _render(ctx: Ctx, s: Service) -> dict[str, str]:
    cfg = ctx.cfg
    repo = next((r for r in cfg.repos if r.name == s.repo), None)
    workdir = (repo.path / s.workdir) if repo else ctx.home
    env_lines = []
    for k, v in sorted(s.env.items()):
        if "\n" in k + v or '"' in v:
            raise ValueError(f"env {k} has an unsupported character")
        env_lines.append(f'Environment="{k}={v}"')
    if s.env_file_secret:
        sec = cfg.secrets.get(s.env_file_secret)
        if sec is None:
            raise ValueError(f"unknown secret {s.env_file_secret}")
        env_lines.append(f"EnvironmentFile={sec.path}")
    timer = s.kind == "timer"
    service = Template((TEMPLATES / "service.unit").read_text()).substitute(
        description=f"LMF {cfg.instance.name} {s.name}",
        type_line="Type=oneshot" if timer else "Type=simple",
        workdir=str(workdir), exec_start=_exec_start(ctx, s),
        env_lines="\n".join(env_lines),
        restart="no" if timer else "on-failure",
        install_block="" if timer else "\n[Install]\nWantedBy=default.target")
    out = {_base(cfg, s) + ".service": service}
    if timer:
        out[_base(cfg, s) + ".timer"] = Template((TEMPLATES / "timer.unit").read_text()).substitute(
            description=f"LMF {cfg.instance.name} {s.name}",
            schedule=s.schedule or "daily", service_unit=_base(cfg, s) + ".service")
    return out


class _Shared:
    def __init__(self):
        self.changed = False


class WriteUnitStep:
    def __init__(self, s: Service, blocked: set[str], shared: _Shared):
        self.s, self.blocked, self.shared = s, blocked, shared
        self.piece = f"unit {s.name}"

    def _go(self, ctx: Ctx, apply: bool) -> Result:
        if self.s.name in self.blocked:
            return Result(self.piece, "skipped (blocked by preflight)")
        try:
            files = _render(ctx, self.s)
        except ValueError as e:
            return Result(self.piece, f"failed ({e})")
        d = unit_dir(ctx.home)
        stale = [n for n, text in files.items()
                 if not (d / n).is_file() or (d / n).read_text() != text]
        if not stale:
            return Result(self.piece, "unchanged")
        if not apply:
            return Result(self.piece, "would change: write " + ", ".join(stale))
        d.mkdir(parents=True, exist_ok=True)
        for n in stale:
            (d / n).write_text(files[n])
        self.shared.changed = True
        return Result(self.piece, "installed")

    def plan(self, ctx: Ctx) -> Result:
        return self._go(ctx, False)

    def apply(self, ctx: Ctx) -> Result:
        return self._go(ctx, True)


class ReloadStep:
    piece = "systemd daemon-reload"

    def __init__(self, shared: _Shared):
        self.shared = shared

    def plan(self, ctx: Ctx) -> Result:
        return Result(self.piece, "unchanged")

    def apply(self, ctx: Ctx) -> Result:
        if not self.shared.changed:
            return Result(self.piece, "unchanged")
        r = _systemctl(ctx, "daemon-reload")
        if r.returncode != 0:
            return Result(self.piece, f"failed (rc {r.returncode})")
        return Result(self.piece, "installed")


def _is_active(ctx: Ctx, unit: str) -> bool:
    r = _systemctl(ctx, "is-active", unit)
    return r.returncode == 0 and r.stdout.strip() == "active"


class ActivateStep:
    """Standby: enable --now. Writer: report only, never touch."""

    def __init__(self, s: Service, blocked: set[str], shared: _Shared):
        self.s, self.blocked, self.shared = s, blocked, shared
        self.piece = f"service {s.name}"

    def _writer(self, ctx: Ctx) -> Result:
        if read_role(ctx.home) != "host":
            return Result(self.piece, "stopped (writer: host is elsewhere)")
        if _is_active(ctx, _activate_unit(ctx.cfg, self.s)):
            return Result(self.piece, "running")
        return Result(self.piece, "stopped (writer: not started; use start-writers)")

    def _go(self, ctx: Ctx, apply: bool) -> Result:
        if self.s.name in self.blocked:
            return Result(self.piece, "skipped (blocked by preflight)")
        if self.s.cls == "writer":
            return self._writer(ctx)
        unit = _activate_unit(ctx.cfg, self.s)
        active = _is_active(ctx, unit)
        if active and not self.shared.changed:
            return Result(self.piece, "running")
        if not apply:
            return Result(self.piece, f"would change: {'restart' if active else 'enable --now'} {unit}")
        if active:
            r = _systemctl(ctx, "restart", unit)
        else:
            r = _systemctl(ctx, "enable", "--now", unit)
        if r.returncode != 0:
            return Result(self.piece, f"failed (systemctl rc {r.returncode})")
        return Result(self.piece, "running")

    def plan(self, ctx: Ctx) -> Result:
        return self._go(ctx, False)

    def apply(self, ctx: Ctx) -> Result:
        return self._go(ctx, True)


def unit_steps(cfg: Config, blocked: set[str]) -> list:
    shared = _Shared()
    svcs = _managed(cfg)
    return ([WriteUnitStep(s, blocked, shared) for s in svcs]
            + [ReloadStep(shared)]
            + [ActivateStep(s, blocked, shared) for s in svcs])


def _writers(cfg: Config) -> list[Service]:
    return [s for s in _managed(cfg) if s.cls == "writer"]


def start_writers(ctx: Ctx, *, i_am_the_host: bool) -> list[Result]:
    if not i_am_the_host:
        return [Result("start-writers", "failed (refused: pass --i-am-the-host to confirm no other host runs writers)")]
    c = ctx.cfg.commit
    if c is None or not (c.writes_committed and c.push_path_configured):
        return [Result("start-writers", "failed (refused: [commit] writes_committed and push_path_configured must both be true)")]
    rows, ok = [], True
    for s in _writers(ctx.cfg):
        unit = _activate_unit(ctx.cfg, s)
        piece = f"service {s.name}"
        if not (unit_dir(ctx.home) / (_base(ctx.cfg, s) + ".service")).is_file():
            rows.append(Result(piece, "failed (unit file missing; run apply first)"))
            ok = False
            continue
        r = _systemctl(ctx, "enable", "--now", unit)
        if r.returncode != 0:
            rows.append(Result(piece, f"failed (systemctl rc {r.returncode})"))
            ok = False
        else:
            rows.append(Result(piece, "running"))
    if ok:
        write_role(ctx.home, "host")
    return rows


def stop_writers(ctx: Ctx) -> list[Result]:
    rows, ok = [], True
    for s in _writers(ctx.cfg):
        piece = f"service {s.name}"
        r = _systemctl(ctx, "disable", "--now", _activate_unit(ctx.cfg, s))
        if s.kind == "timer":
            _systemctl(ctx, "stop", _base(ctx.cfg, s) + ".service")
        if r.returncode != 0:
            rows.append(Result(piece, f"failed (systemctl rc {r.returncode})"))
            ok = False
        else:
            rows.append(Result(piece, "stopped (writer: host is elsewhere)"))
    if ok:
        write_role(ctx.home, "standby")
    return rows


def check_units(ctx: Ctx) -> list[Result]:
    role = read_role(ctx.home)
    rows = []
    for s in _managed(ctx.cfg):
        piece = f"service {s.name}"
        active = _is_active(ctx, _activate_unit(ctx.cfg, s))
        if s.cls == "writer" and active and role == "standby":
            rows.append(Result(piece, "failed (writer running but role is standby)"))
        elif s.cls == "writer" and not active and role == "host":
            rows.append(Result(piece, "failed (writer not running but role is host)"))
        elif active:
            rows.append(Result(piece, "running"))
        elif s.cls == "writer":
            rows.append(Result(piece, "stopped (writer: host is elsewhere)"))
        else:
            rows.append(Result(piece, "stopped"))
    return rows
