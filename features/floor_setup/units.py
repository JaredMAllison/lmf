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

import re
import shlex
from pathlib import Path
from string import Template

from features.floor_setup import preflight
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


class InvalidField(ValueError):
    pass


def _clean(field: str, value: str) -> str:
    """Reject control characters (incl. newlines) before they reach a unit file."""
    if any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise InvalidField(f"invalid character in {field}")
    return value


_ENV_KEY = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def _exec_start(ctx: Ctx, s: Service) -> str:
    _clean("command", s.command)
    argv = shlex.split(s.command)
    if not argv:
        raise InvalidField("invalid character in command")
    if s.venv and s.repo and argv[0] in PYTHONS:
        argv[0] = str(venv_python(ctx, s.repo))
    return " ".join(_q(a) for a in argv)


def _render(ctx: Ctx, s: Service) -> dict[str, str]:
    cfg = ctx.cfg
    repo = next((r for r in cfg.repos if r.name == s.repo), None)
    workdir = (repo.path / s.workdir) if repo else ctx.home
    _clean("workdir", str(workdir))
    schedule = _clean("schedule", s.schedule or "daily")
    env_lines = []
    for k, v in sorted(s.env.items()):
        _clean("env key", k)
        _clean("env value", v)
        if not _ENV_KEY.match(k):
            raise InvalidField("invalid character in env key")
        v = v.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%")
        env_lines.append(f'Environment="{k}={v}"')
    if s.bind_env:
        if not _ENV_KEY.match(s.bind_env):
            raise InvalidField("invalid character in bind_env")
        env_lines.append(f'Environment="{s.bind_env}={",".join(s.bind)}"')
    if s.env_file_secret:
        sec = cfg.secrets.get(s.env_file_secret)
        if sec is None:
            raise InvalidField(f"unknown secret {s.env_file_secret}")
        env_lines.append(f"EnvironmentFile={_clean('secret path', str(sec.path)).replace('%', '%%')}")
    timer = s.kind == "timer"
    desc = _clean("description", f"LMF {cfg.instance.name} {s.name}")
    service = Template((TEMPLATES / "service.unit").read_text()).substitute(
        description=desc,
        type_line="Type=oneshot" if timer else "Type=simple",
        workdir=str(workdir).replace("%", "%%"), exec_start=_exec_start(ctx, s),
        env_lines="\n".join(env_lines),
        restart="no" if timer else "on-failure",
        install_block="" if timer else "\n[Install]\nWantedBy=default.target")
    out = {_base(cfg, s) + ".service": service}
    if timer:
        out[_base(cfg, s) + ".timer"] = Template((TEMPLATES / "timer.unit").read_text()).substitute(
            description=desc, schedule=schedule, service_unit=_base(cfg, s) + ".service")
    return out


class _Shared:
    def __init__(self):
        self.changed: set[str] = set()   # services whose own unit file changed (or would)
        self.failed: set[str] = set()    # services whose unit could not be rendered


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
            self.shared.failed.add(self.s.name)
            return Result(self.piece, f"failed ({e})")
        d = unit_dir(ctx.home)
        stale = [n for n, text in files.items()
                 if not (d / n).is_file() or (d / n).read_text() != text]
        if not stale:
            return Result(self.piece, "unchanged")
        self.shared.changed.add(self.s.name)
        if not apply:
            return Result(self.piece, "would change: write " + ", ".join(stale))
        d.mkdir(parents=True, exist_ok=True)
        for n in stale:
            (d / n).write_text(files[n])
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
        if self.shared.changed:
            return Result(self.piece, "would change: daemon-reload")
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


def _is_enabled(ctx: Ctx, unit: str) -> bool:
    r = _systemctl(ctx, "is-enabled", unit)
    return r.returncode == 0 and r.stdout.strip().startswith("enabled")


class ActivateStep:
    """Standby: enable/start/restart. Writer: read-only probes, never touch."""

    def __init__(self, s: Service, blocked: set[str], shared: _Shared):
        self.s, self.blocked, self.shared = s, blocked, shared
        self.piece = f"service {s.name}"

    def _writer(self, ctx: Ctx, skip: Result | None) -> Result:
        """Writers are only probed. A running writer on a standby is reported
        even when the unit is otherwise blocked or invalid: that is the loud case."""
        unit = _activate_unit(ctx.cfg, self.s)
        if read_role(ctx.home) != "host":
            if _is_active(ctx, unit) or _is_enabled(ctx, unit):
                return Result(self.piece, "failed (writer running but role is standby)")
            return skip or Result(self.piece, "stopped (writer: host is elsewhere)")
        if skip:
            return skip
        if not _is_active(ctx, unit):
            return Result(self.piece, "failed (writer not running but role is host)")
        if self.s.name in self.shared.changed:
            return Result(self.piece, "warning (unit changed while running; stop-writers then start-writers to apply)")
        return Result(self.piece, "running")

    def _go(self, ctx: Ctx, apply: bool) -> Result:
        skip = None
        if self.s.name in self.blocked:
            skip = Result(self.piece, "skipped (blocked by preflight)")
        elif self.s.name in self.shared.failed:
            skip = Result(self.piece, "skipped (unit file invalid)")
        if self.s.cls == "writer":
            return self._writer(ctx, skip)
        if skip:
            return skip
        unit = _activate_unit(ctx.cfg, self.s)
        active = _is_active(ctx, unit)
        enabled = _is_enabled(ctx, unit)
        own_changed = self.s.name in self.shared.changed
        if active and enabled and not own_changed:
            return Result(self.piece, "running")
        if not active:
            cmds = [["enable", "--now", unit]]
        else:
            cmds = []
            if own_changed:
                cmds.append(["restart", unit])
            if not enabled:
                cmds.append(["enable", unit])
        if not apply:
            return Result(self.piece, "would change: " + "; ".join(" ".join(c) for c in cmds))
        for c in cmds:
            r = _systemctl(ctx, *c)
            if r.returncode != 0:
                return Result(self.piece, f"failed (systemctl {c[0]} rc {r.returncode})")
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
    writers = _writers(ctx.cfg)
    _, blocked = preflight.run(ctx)
    bad = [w.name for w in writers if w.name in blocked]
    if bad:
        return [Result("start-writers", f"failed (refused: writer blocked by preflight: {', '.join(bad)})")]
    for w in writers:
        if not (unit_dir(ctx.home) / (_base(ctx.cfg, w) + ".service")).is_file():
            return [Result(f"service {w.name}", "failed (unit file missing; run apply first)")]
    started: list[Service] = []
    for w in writers:
        unit = _activate_unit(ctx.cfg, w)
        r = _systemctl(ctx, "enable", "--now", unit)
        if r.returncode != 0:
            what = f"could not start {w.name}"
        elif not _is_active(ctx, unit):
            what = f"writer did not stay running: {w.name}"
        else:
            started.append(w)
            continue
        stuck = []
        for x in [*started, w]:
            if _systemctl(ctx, "disable", "--now", _activate_unit(ctx.cfg, x)).returncode != 0:
                stuck.append(x.name)
            if x.kind == "timer":
                _systemctl(ctx, "stop", _base(ctx.cfg, x) + ".service")
        names = ", ".join(x.name for x in started) or "none"
        tail = f"; COULD NOT roll back: {', '.join(stuck)}" if stuck else ""
        return [Result(f"service {w.name}",
                       f"failed ({what}; rolled back: {names}{tail}; role stays {read_role(ctx.home)})")]
    write_role(ctx.home, "host")
    return [Result(f"service {w.name}", "running") for w in started]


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
            rows.append(Result(piece, "failed (standby not running)"))
    return rows
