"""Preflight tests: real files and real sockets, runner recorded."""
import socket
import subprocess
from pathlib import Path

from features.floor_setup import preflight
from features.floor_setup.config import load_config
from features.floor_setup.core import Ctx, RecordingRunner

EXAMPLE = Path(__file__).resolve().parent.parent / "example.toml"


def _ctx(tmp_path, runner=None, edit=None):
    text = EXAMPLE.read_text()
    if edit:
        text = edit(text)
    p = tmp_path / "cfg.toml"
    p.write_text(text)
    cfg = load_config(p, home=tmp_path)
    return Ctx(cfg, tmp_path, runner or RecordingRunner(passthrough=set()), dry=True)


def _row(rows, piece):
    return next(r for r in rows if r.piece == piece)


def test_missing_secret_blocks_service(tmp_path):
    ctx = _ctx(tmp_path)
    rows, blocked = preflight.run(ctx)
    assert "surfacing" in blocked  # needs git_token, absent
    assert _row(rows, "surfacing").state == "skipped (missing secret git_token)"


def test_secret_wrong_mode_blocks_and_is_not_chmodded(tmp_path):
    ctx = _ctx(tmp_path)
    sec = ctx.cfg.secrets["git_token"].path
    sec.parent.mkdir(parents=True)
    sec.write_text("x")
    sec.chmod(0o644)
    rows, blocked = preflight.run(ctx)
    assert "surfacing" in blocked
    assert _row(rows, "surfacing").state == "skipped (secret git_token mode 644, need 600)"
    assert sec.stat().st_mode & 0o777 == 0o644


def test_port_in_use_blocks_service(tmp_path):
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    s.listen()
    port = s.getsockname()[1]
    try:
        ctx = _ctx(tmp_path, edit=lambda t: t.replace("port = 7832", f"port = {port}"))
        rows, blocked = preflight.run(ctx)
    finally:
        s.close()
    assert "webhook" in blocked
    assert any(r.piece == "webhook" and str(port) in r.state for r in rows)


def test_port_held_by_own_unit_is_not_in_use(tmp_path):
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    s.listen()
    port = s.getsockname()[1]
    runner = RecordingRunner(passthrough=set(), responses={
        ("systemctl", "--user", "show"): subprocess.CompletedProcess([], 0, "MainPID=4242\n", ""),
    })
    try:
        ctx = _ctx(tmp_path, runner, edit=lambda t: t.replace("port = 7832", f"port = {port}"))
        for sec in ctx.cfg.secrets.values():  # satisfy secrets so only the port matters
            sec.path.parent.mkdir(parents=True, exist_ok=True)
            sec.path.write_text("x")
            sec.path.chmod(0o600)
        _, blocked = preflight.run(ctx)
    finally:
        s.close()
    assert "webhook" not in blocked


def test_python_version_ok(tmp_path):
    rows, _ = preflight.run(_ctx(tmp_path))
    assert _row(rows, "python").state == "installed"


def test_missing_tool_is_failed_row(tmp_path):
    runner = RecordingRunner(passthrough=set(), responses={
        ("podman", "--version"): subprocess.CompletedProcess(["podman", "--version"], 127, "", ""),
    })
    rows, _ = preflight.run(_ctx(tmp_path, runner))
    assert _row(rows, "podman").state.startswith("failed (")


def test_warnings_are_warning_not_failed(tmp_path):
    # Default recorded responses: empty output, so linger is not "yes".
    rows, _ = preflight.run(_ctx(tmp_path))
    assert _row(rows, "linger").state.startswith("warning (")
    assert not any(r.state.startswith("failed") for r in rows)


def test_multiple_block_reasons_yield_one_row(tmp_path):
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    s.listen()
    port = s.getsockname()[1]
    try:
        ctx = _ctx(tmp_path, edit=lambda t: t.replace("port = 7832", f"port = {port}"))
        rows, blocked = preflight.run(ctx)
    finally:
        s.close()
    mine = [r for r in rows if r.piece == "webhook"]
    assert len(mine) == 1
    assert mine[0].state == f"skipped (missing secret git_token; port {port} in use)"


def test_port_held_by_own_container_is_not_in_use(tmp_path):
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    s.listen()
    port = s.getsockname()[1]
    runner = RecordingRunner(passthrough=set(), responses={
        ("podman", "ps"): subprocess.CompletedProcess([], 0, "lmf-example_metrics_1\n", ""),
    })
    extra = ('\n[[service]]\nname = "metrics"\nclass = "standby"\nkind = "container"\n'
             f'repo = "cockpit"\ncommand = "serve"\nport = {port}\n[service.container]\n'
             'build_repo = "cockpit"\ndockerfile = "Dockerfile"\ninternal_port = 8081\n')
    try:
        ctx = _ctx(tmp_path, runner, edit=lambda t: t + extra)
        rows, blocked = preflight.run(ctx)
    finally:
        s.close()
    assert "metrics" not in blocked
    assert not any(r.piece == "metrics" and "in use" in r.state for r in rows)


def test_operator_htpasswd_and_backup_secret_are_mode_checked(tmp_path):
    """I1: secrets named only by an operator / repo / backup still need mode 600."""
    ctx = _ctx(tmp_path)
    for name in ("alice_htpasswd", "backup_password", "git_token"):
        p = ctx.cfg.secrets[name].path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("x")
        p.chmod(0o644)
    rows, _ = preflight.run(ctx)
    assert _row(rows, "secret alice_htpasswd").state == "skipped (secret alice_htpasswd mode 644, need 600)"
    assert _row(rows, "secret backup_password").state == "skipped (secret backup_password mode 644, need 600)"
    assert ctx.cfg.secrets["alice_htpasswd"].path.stat().st_mode & 0o777 == 0o644
    ctx.cfg.secrets["alice_htpasswd"].path.chmod(0o600)
    rows, _ = preflight.run(ctx)
    assert not any(r.piece == "secret alice_htpasswd" for r in rows)


def test_toolchain_row_does_not_collide_with_compose_step(tmp_path):
    """M8"""
    rows, _ = preflight.run(_ctx(tmp_path))
    pieces = [r.piece for r in rows]
    assert "compose provider" in pieces and "compose" not in pieces
