"""Unit step tests: files are real (tmp home); systemctl goes through RecordingRunner."""
import subprocess

import pytest

from features.floor_setup import units
from features.floor_setup.config import (
    Commit, Config, Instance, Repo, Secret, Service)
from features.floor_setup.core import Ctx, RecordingRunner
from features.floor_setup.state import read_role, write_role

UDIR = ".config/systemd/user"


def svc(name, cls, kind="unit", venv=False, env_secret=None, schedule=None,
        command="python app.py --x", env=None):
    return Service(name, cls, kind, "app", "sub", command, schedule, venv,
                   env or {}, env_secret, [], None, None)


def make(tmp_path, services, writes=True, push=True, responses=None):
    clone = tmp_path / "clone"
    clone.mkdir(exist_ok=True)
    cfg = Config(
        instance=Instance("t", "h", "10.0.0.1"),
        repos=[Repo("app", "u", clone, "main", "ff-only", None)],
        operators=[], services=services,
        secrets={"envf": Secret("envf", tmp_path / "sec" / "envf")},
        backup=None, commit=Commit(writes, push))
    ctx = Ctx(cfg, tmp_path, RecordingRunner(responses=responses), dry=False)
    return ctx


def apply_all(ctx, blocked=None):
    return [s.apply(ctx) for s in units.unit_steps(ctx.cfg, blocked or set())]


def sysargs(ctx):
    return [c[2:] for c in ctx.runner.calls if c[:2] == ["systemctl", "--user"]]


def test_apply_writes_units_for_all_services(tmp_path):
    ctx = make(tmp_path, [
        svc("web", "standby", venv=True, env_secret="envf", env={"A": "b"}),
        svc("eng", "writer", kind="timer", schedule="*:0/15")])
    (tmp_path / "sec").mkdir()
    (tmp_path / "sec" / "envf").write_text("TOPSECRET=hunter2\n")
    apply_all(ctx)
    d = tmp_path / UDIR
    web = (d / "lmf-t-web.service").read_text()
    assert f"ExecStart={tmp_path}/.local/share/lmf/venvs/app/bin/python app.py --x" in web
    assert f"WorkingDirectory={tmp_path}/clone/sub" in web
    assert f"EnvironmentFile={tmp_path}/sec/envf" in web
    assert "hunter2" not in web and "hunter2" not in "".join(map(str, ctx.runner.calls))
    assert 'Environment="A=b"' in web
    assert (d / "lmf-t-eng.service").exists()
    assert "OnCalendar=*:0/15" in (d / "lmf-t-eng.timer").read_text()


def test_apply_starts_standby_never_writer(tmp_path):
    ctx = make(tmp_path, [svc("web", "standby"), svc("eng", "writer", kind="timer", schedule="daily"),
                          svc("hook", "writer")])
    apply_all(ctx)
    mut = ctx.runner.mutating_calls()
    assert ["systemctl", "--user", "enable", "--now", "lmf-t-web.service"] in mut
    for c in ctx.runner.mutating_calls():
        assert not any("lmf-t-eng" in a or "lmf-t-hook" in a for a in c), c


def test_apply_leaves_running_writers_alone_on_host(tmp_path):
    ctx = make(tmp_path, [svc("hook", "writer")], responses={
        ("systemctl", "--user", "is-active"): subprocess.CompletedProcess([], 0, "active\n", "")})
    write_role(tmp_path, "host")
    apply_all(ctx)
    ctx.runner.calls.clear()
    rows = apply_all(ctx)
    assert ctx.runner.mutating_calls() == []
    assert any(r.state == "running" for r in rows)


def test_writer_row_on_standby(tmp_path):
    ctx = make(tmp_path, [svc("hook", "writer")])
    rows = apply_all(ctx)
    assert "stopped (writer: host is elsewhere)" in [r.state for r in rows]


def test_start_writers_refuses_without_flag_or_commit_config(tmp_path):
    ctx = make(tmp_path, [svc("hook", "writer")])
    r = units.start_writers(ctx, i_am_the_host=False)
    assert r[0].state.startswith("failed") and "--i-am-the-host" in r[0].state
    ctx2 = make(tmp_path, [svc("hook", "writer")], writes=False)
    r = units.start_writers(ctx2, i_am_the_host=True)
    assert r[0].state.startswith("failed") and "[commit]" in r[0].state
    ctx3 = make(tmp_path, [svc("hook", "writer")], push=False)
    assert "[commit]" in units.start_writers(ctx3, i_am_the_host=True)[0].state
    assert ctx.runner.calls == ctx2.runner.calls == ctx3.runner.calls == []
    assert read_role(tmp_path) == "standby"


def test_start_writers_enables_and_sets_role(tmp_path):
    ctx = make(tmp_path, [svc("eng", "writer", kind="timer", schedule="daily"),
                          svc("hook", "writer"), svc("web", "standby")],
               responses={("systemctl", "--user", "is-active"): CP("active\n")})
    apply_all(ctx)
    ctx.runner.calls.clear()
    rows = units.start_writers(ctx, i_am_the_host=True)
    assert [c for c in sysargs(ctx) if c[0] in ("enable", "disable")] == [["enable", "--now", "lmf-t-eng.timer"],
                            ["enable", "--now", "lmf-t-hook.service"]]
    assert all(r.state == "running" for r in rows)
    assert read_role(tmp_path) == "host"
    ctx.runner.calls.clear()
    units.stop_writers(ctx)
    assert ["disable", "--now", "lmf-t-hook.service"] in sysargs(ctx)
    assert ["disable", "--now", "lmf-t-eng.timer"] in sysargs(ctx)
    assert not any("web" in a for c in sysargs(ctx) for a in c)
    assert read_role(tmp_path) == "standby"


def test_blocked_service_is_skipped(tmp_path):
    ctx = make(tmp_path, [svc("web", "standby")])
    rows = apply_all(ctx, {"web"})
    assert all(r.state.startswith("skipped (") for r in rows if "reload" not in r.piece)
    assert not any("enable" in c for c in ctx.runner.calls)


def test_unchanged_when_rendered_unit_identical(tmp_path):
    ctx = make(tmp_path, [svc("hook", "writer")])
    apply_all(ctx)
    ctx.runner.calls.clear()
    apply_all(ctx)
    assert not any("daemon-reload" in c for c in ctx.runner.calls)
    assert ctx.runner.mutating_calls() == []
    f = tmp_path / UDIR / "lmf-t-hook.service"
    m = f.stat().st_mtime_ns
    apply_all(ctx)
    assert f.stat().st_mtime_ns == m


def test_single_daemon_reload_per_apply(tmp_path):
    ctx = make(tmp_path, [svc("a", "writer"), svc("b", "writer")])
    apply_all(ctx)
    assert sum("daemon-reload" in c for c in ctx.runner.calls) == 1


def test_plan_changes_nothing(tmp_path):
    ctx = make(tmp_path, [svc("web", "standby")])
    rows = [s.plan(ctx) for s in units.unit_steps(ctx.cfg, set())]
    assert not (tmp_path / UDIR).exists()
    assert ctx.runner.mutating_calls() == []
    assert rows[0].state.startswith("would change")


def test_check_flags_role_mismatch(tmp_path):
    ctx = make(tmp_path, [svc("hook", "writer")], responses={
        ("systemctl", "--user", "is-active"): subprocess.CompletedProcess([], 0, "active\n", "")})
    rows = units.check_units(ctx)
    assert rows[0].state == "failed (writer running but role is standby)"
    write_role(tmp_path, "host")
    ctx2 = make(tmp_path, [svc("hook", "writer")])
    assert units.check_units(ctx2)[0].state.startswith("failed (writer not running")


def CP(out="", rc=0):
    return subprocess.CompletedProcess([], rc, out, "")


def test_partial_start_writers_rolls_back(tmp_path):
    ctx = make(tmp_path, [svc("a", "writer"), svc("b", "writer")], responses={
        ("systemctl", "--user", "enable", "--now", "lmf-t-b.service"): CP(rc=1)})
    apply_all(ctx)
    ctx.runner.calls.clear()
    rows = units.start_writers(ctx, i_am_the_host=True)
    assert len(rows) == 1 and rows[0].state.startswith("failed (") and "b" in rows[0].state
    assert "rolled back" in rows[0].state
    assert ["disable", "--now", "lmf-t-a.service"] in sysargs(ctx)
    assert read_role(tmp_path) == "standby"


def test_start_writers_refuses_when_writer_blocked(tmp_path):
    ctx = make(tmp_path, [Service("w", "writer", "unit", "app", ".", "x", None, False, {},
                                  "envf", [], None, None)])
    apply_all(ctx)
    ctx.runner.calls.clear()
    rows = units.start_writers(ctx, i_am_the_host=True)  # secret file absent
    assert rows[0].state.startswith("failed (refused") and ctx.runner.mutating_calls() == []
    assert read_role(tmp_path) == "standby"


def test_writer_active_on_standby_row_failed(tmp_path):
    ctx = make(tmp_path, [svc("hook", "writer")], responses={
        ("systemctl", "--user", "is-active"): CP("active\n")})
    rows = apply_all(ctx)
    assert rows[-1].state == "failed (writer running but role is standby)"
    assert ctx.runner.mutating_calls() == [["systemctl", "--user", "daemon-reload"]]


def test_writer_changed_while_running_warns(tmp_path):
    ctx = make(tmp_path, [svc("hook", "writer")], responses={
        ("systemctl", "--user", "is-active"): CP("active\n")})
    write_role(tmp_path, "host")
    apply_all(ctx)
    ctx.cfg.services[0] = svc("hook", "writer", command="python other.py")
    rows = apply_all(ctx)
    assert rows[-1].state.startswith("warning (unit changed while running")
    assert not any(c[2] in ("restart", "stop", "start") for c in ctx.runner.calls if len(c) > 2)


def test_newline_in_command_rejected(tmp_path):
    ctx = make(tmp_path, [svc("web", "standby", command="python a.py\nExecStartPre=/bin/evil")])
    rows = apply_all(ctx)
    assert rows[0].state == "failed (invalid character in command)"
    assert not (tmp_path / UDIR).exists()
    assert ctx.runner.mutating_calls() == []


def test_percent_in_env_escaped(tmp_path):
    ctx = make(tmp_path, [svc("web", "standby", env={"A": "100%h"})])
    apply_all(ctx)
    assert 'Environment="A=100%%h"' in (tmp_path / UDIR / "lmf-t-web.service").read_text()


def test_plan_reports_pending_restart(tmp_path):
    ctx = make(tmp_path, [svc("web", "standby"), svc("other", "standby")], responses={
        ("systemctl", "--user", "is-active"): CP("active\n"),
        ("systemctl", "--user", "is-enabled"): CP("enabled\n")})
    apply_all(ctx)
    ctx.cfg.services[0] = svc("web", "standby", command="python new.py")
    rows = [s.plan(ctx) for s in units.unit_steps(ctx.cfg, set())]
    states = {r.piece: r.state for r in rows}
    assert states["systemd daemon-reload"] == "would change: daemon-reload"
    assert states["service web"].startswith("would change: restart")
    assert states["service other"] == "running"


def test_inactive_writer_on_host_is_failed(tmp_path):
    ctx = make(tmp_path, [svc("hook", "writer")])
    write_role(tmp_path, "host")
    assert apply_all(ctx)[-1].state == "failed (writer not running but role is host)"


def test_rollback_reports_stuck_disable_and_stops_timer_service(tmp_path):
    ctx = make(tmp_path, [svc("a", "writer", kind="timer", schedule="daily"), svc("b", "writer")], responses={
        ("systemctl", "--user", "enable", "--now", "lmf-t-b.service"): CP(rc=1),
        ("systemctl", "--user", "disable", "--now", "lmf-t-a.timer"): CP(rc=1)})
    apply_all(ctx)
    rows = units.start_writers(ctx, i_am_the_host=True)
    assert "COULD NOT roll back: a" in rows[0].state
    assert ["stop", "lmf-t-a.service"] in sysargs(ctx)


def test_running_writer_on_standby_is_failed_even_when_blocked(tmp_path):
    """M2: the loud case is never hidden behind a blocked row."""
    ctx = make(tmp_path, [Service("w", "writer", "unit", "app", ".", "x", None, False, {},
                                  "envf", [], None, None)],
               responses={("systemctl", "--user", "is-active"): CP("active\n")})
    rows = apply_all(ctx, blocked={"w"})
    assert rows[-1].state == "failed (writer running but role is standby)"
    (tmp_path / "q").mkdir()
    quiet = make(tmp_path / "q", [svc("w", "writer")])
    assert apply_all(quiet, blocked={"w"})[-1].state == "skipped (blocked by preflight)"


def test_start_writers_verifies_active_and_rolls_back(tmp_path):
    """M7a"""
    ctx = make(tmp_path, [svc("a", "writer"), svc("b", "writer")], responses={
        ("systemctl", "--user", "is-active", "lmf-t-a.service"): CP("active\n"),
        ("systemctl", "--user", "is-active", "lmf-t-b.service"): CP("inactive\n", 3)})
    apply_all(ctx)
    ctx.runner.calls.clear()
    rows = units.start_writers(ctx, i_am_the_host=True)
    assert len(rows) == 1 and rows[0].piece == "service b"
    assert rows[0].state.startswith("failed (writer did not stay running")
    assert ["disable", "--now", "lmf-t-a.service"] in sysargs(ctx)
    assert ["disable", "--now", "lmf-t-b.service"] in sysargs(ctx)
    assert read_role(tmp_path) == "standby"


def test_rollback_message_reports_the_actual_role(tmp_path):
    """M7b: not 'stays standby' when the role is host."""
    ctx = make(tmp_path, [svc("a", "writer")], responses={
        ("systemctl", "--user", "enable", "--now", "lmf-t-a.service"): CP(rc=1)})
    apply_all(ctx)
    write_role(tmp_path, "host")
    state = units.start_writers(ctx, i_am_the_host=True)[0].state
    assert "role stays host" in state and "role stays standby" not in state


def test_unit_bind_env_rendered(tmp_path):
    s = svc("web", "standby")
    s = Service(*[getattr(s, f) for f in s.__dataclass_fields__ if f not in ("bind", "bind_env")],
                bind=("127.0.0.1", "10.77.0.1"), bind_env="MARLIN_BIND")
    ctx = make(tmp_path, [s])
    text = units._render(ctx, s)[units._base(ctx.cfg, s) + ".service"]
    assert 'Environment="MARLIN_BIND=127.0.0.1,10.77.0.1"' in text


def test_unit_without_bind_env_has_no_bind_line(tmp_path):
    s = svc("web", "standby")
    ctx = make(tmp_path, [s])
    assert "BIND" not in units._render(ctx, s)[units._base(ctx.cfg, s) + ".service"]
