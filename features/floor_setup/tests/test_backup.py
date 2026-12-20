"""Backup tests: files are real (tmp home); network/systemd go through the runner."""
import bz2
import hashlib
import os
import platform
import subprocess
from datetime import datetime, timedelta, timezone

import pytest

from features.floor_setup import backup
from features.floor_setup.config import Backup, Config, Instance, Secret
from features.floor_setup.core import Ctx, RecordingRunner

BIN = b"#!/bin/sh\necho restic\n"
BLOB = bz2.compress(BIN)
SHA = hashlib.sha256(BLOB).hexdigest()


class CurlRunner(RecordingRunner):
    """curl 'downloads' fixed bytes into the -o path."""
    def __init__(self, blob=BLOB, **kw):
        super().__init__(passthrough={"git", "openssl", "ssh-keygen"}, **kw)
        self.blob = blob

    def run(self, argv, **kw):
        if argv[0] == "curl":
            self.calls.append(list(argv))
            open(argv[argv.index("-o") + 1], "wb").write(self.blob)
            return subprocess.CompletedProcess(argv, 0, "", "")
        return super().run(argv, **kw)


def make(tmp_path, sha=SHA, runner=None, secret=True):
    pw = tmp_path / "sec" / "pw"
    if secret:
        pw.parent.mkdir(exist_ok=True)
        pw.write_text("TOPSECRETPW\n")
        pw.chmod(0o600)
    b = Backup("192.0.2.10", "alice", "/srv/backup/example", [tmp_path / "my vault", tmp_path / "docs"],
               "*-*-* 02:00:00", "backup_password", "0.16.0", sha)
    cfg = Config(instance=Instance("t", "h", "192.0.2.1"), repos=[], operators=[], services=[],
                 secrets={"backup_password": Secret("backup_password", pw)}, backup=b, commit=None)
    return Ctx(cfg, tmp_path, runner or CurlRunner(), dry=False)


def run_all(ctx):
    return [s.apply(ctx) for s in backup.backup_steps(ctx.cfg)]


def row(rows, piece):
    return next(r for r in rows if r.piece == piece)


@pytest.mark.skipif(platform.machine() not in ("x86_64", "aarch64"), reason="arch")
def test_restic_download_verified(tmp_path):
    ctx = make(tmp_path, sha="0" * 64)
    r = backup.ResticStep().apply(ctx)
    assert r.state == "failed (checksum)"
    assert not (tmp_path / ".local/bin/restic").exists()
    ctx = make(tmp_path)
    assert backup.ResticStep().apply(ctx).state == "installed"
    p = tmp_path / ".local/bin/restic"
    assert p.read_bytes() == BIN and (p.stat().st_mode & 0o777) == 0o755
    n = len(ctx.runner.calls)
    assert backup.ResticStep().apply(ctx).state == "unchanged"
    assert len(ctx.runner.calls) == n  # no second download


def test_restic_unsupported_arch(tmp_path, monkeypatch):
    monkeypatch.setattr(platform, "machine", lambda: "riscv64")
    assert backup.ResticStep().apply(make(tmp_path)).state == "failed (unsupported arch riscv64)"


def test_plan_makes_no_changes(tmp_path):
    ctx = make(tmp_path)
    rows = [s.plan(ctx) for s in backup.backup_steps(ctx.cfg)]
    assert all(r.state.startswith("would change") or r.state.startswith("failed (unsupported")
               for r in rows if r.piece != "backup script"), rows
    assert not (tmp_path / ".ssh").exists() and not (tmp_path / ".local").exists()
    assert not any(c[0] in ("curl", "ssh-keygen") for c in ctx.runner.calls)
    assert ctx.runner.mutating_calls() == []


def test_backup_key_generated_once(tmp_path):
    ctx = make(tmp_path)
    r1 = backup.KeyStep().apply(ctx)
    key = str(tmp_path / ".ssh" / "lmf-backup")
    assert ["ssh-keygen", "-t", "ed25519", "-N", "", "-f", key] in ctx.runner.calls
    assert r1.state == "installed"
    assert r1.why.startswith('install on the receiving machine: restrict,command="internal-sftp" ssh-ed25519 ')
    assert r1.why.endswith(" lmf-backup")
    assert (tmp_path / ".ssh").stat().st_mode & 0o777 == 0o700
    ctx.runner.calls.clear()
    assert backup.KeyStep().apply(ctx).state == "unchanged"
    assert ctx.runner.calls == []


def test_ssh_alias_disables_agent(tmp_path):
    ctx = make(tmp_path)
    ssh = tmp_path / ".ssh"
    ssh.mkdir()
    orig = "# my config\nHost box\n    User bob\n\nHost *\n    ServerAliveInterval 30\n"
    (ssh / "config").write_text(orig)
    assert backup.SshAliasStep().apply(ctx).state == "installed"
    conf = (ssh / "config.d" / "lmf-backup.conf").read_text()
    assert "IdentityAgent none" in conf and "IdentitiesOnly yes" in conf
    assert "HostName 192.0.2.10" in conf and "User alice" in conf
    text = (ssh / "config").read_text()
    assert text.index(backup.INCLUDE) < text.index("Host *")
    assert text.replace(backup.INCLUDE + "\n", "") == orig  # everything else untouched
    assert (ssh / "config").stat().st_mode & 0o777 == 0o600
    assert backup.SshAliasStep().apply(ctx).state == "unchanged"
    assert (ssh / "config").read_text().count(backup.INCLUDE) == 1


def test_ssh_include_at_top_when_no_host_star(tmp_path):
    ctx = make(tmp_path)
    assert backup.SshAliasStep().apply(ctx).state == "installed"
    assert (tmp_path / ".ssh/config").read_text().startswith(backup.INCLUDE + "\n")


def test_timer_is_persistent(tmp_path):
    ctx = make(tmp_path)
    assert backup.TimerStep().apply(ctx).state == "running"
    t = (tmp_path / ".config/systemd/user/lmf-t-backup.timer").read_text()
    assert "Persistent=true" in t and "OnCalendar=*-*-* 02:00:00" in t
    assert ["systemctl", "--user", "enable", "--now", "lmf-t-backup.timer"] in ctx.runner.calls


def test_password_passed_by_file(tmp_path):
    ctx = make(tmp_path)
    assert backup.ScriptStep().apply(ctx).state == "installed"
    p = tmp_path / ".local/bin/lmf-backup.sh"
    s = p.read_text()
    assert f"--password-file \"$PWFILE\"" in s and str(tmp_path / "sec" / "pw") in s
    assert "TOPSECRETPW" not in s
    assert "sftp:lmf-backup:/srv/backup/example" in s
    assert f"'{tmp_path}/my vault'" in s  # quoted for sh
    assert p.stat().st_mode & 0o777 == 0o700


def test_missing_secret_skips(tmp_path):
    ctx = make(tmp_path, secret=False)
    assert backup.ScriptStep().apply(ctx).state == "skipped (missing secret backup_password)"
    assert backup.TimerStep().apply(ctx).state == "skipped (missing secret backup_password)"


@pytest.mark.skipif(platform.machine() not in ("x86_64", "aarch64"), reason="arch")
def test_second_apply_is_idempotent(tmp_path):
    active = subprocess.CompletedProcess([], 0, "active\n", "")
    enabled = subprocess.CompletedProcess([], 0, "enabled\n", "")
    ctx = make(tmp_path, runner=CurlRunner(responses={
        ("systemctl", "--user", "is-active"): active,
        ("systemctl", "--user", "is-enabled"): enabled}))
    run_all(ctx)
    ctx.runner.calls.clear()
    rows = run_all(ctx)
    assert ctx.runner.mutating_calls() == []
    assert not any(c[0] in ("curl", "ssh-keygen") for c in ctx.runner.calls)
    assert [r.state for r in rows] == ["unchanged", "unchanged", "unchanged", "unchanged", "running"]
    assert sum("restrict,command" in r.why for r in rows) == 1


def _show(ts, status="0"):
    out = f"ExecMainExitTimestamp={ts}\nExecMainStatus={status}\n"
    return CurlRunner(responses={("systemctl", "--user", "show"): subprocess.CompletedProcess([], 0, out, "")})


def _fmt(dt):
    return dt.strftime("%a %Y-%m-%d %H:%M:%S UTC")


def _stamp(ctx, age_hours):
    p = backup.success_stamp(ctx.home)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("")
    t = (datetime.now(timezone.utc) - timedelta(hours=age_hours)).timestamp()
    os.utime(p, (t, t))


def _check(tmp_path, ts, status="0", stamp_age=None, timer="active"):
    tmp_path.mkdir(parents=True, exist_ok=True)
    runner = _show(ts, status)
    runner.responses[("systemctl", "--user", "is-active")] = subprocess.CompletedProcess(
        [], 0 if timer == "active" else 3, timer + "\n", "")
    ctx = make(tmp_path, runner=runner)
    if stamp_age is not None:
        _stamp(ctx, stamp_age)
    return backup.check_backup(ctx).state


def test_check_warns_when_stale(tmp_path):
    ran = _fmt(datetime.now(timezone.utc) - timedelta(hours=3))
    assert _check(tmp_path, ran, stamp_age=49.1) == "warning (last successful backup 49h ago)"


def test_check_states(tmp_path):
    ran = _fmt(datetime.now(timezone.utc) - timedelta(hours=3))
    assert _check(tmp_path / "a", ran, stamp_age=3) == "running"
    assert _check(tmp_path / "b", ran, "2", stamp_age=3) == "warning (last backup exited 2; last success 3h ago)"
    assert _check(tmp_path / "c", ran, "2") == "warning (last backup exited 2; no success recorded)"
    assert _check(tmp_path / "d", "") == "warning (backup has not run yet)"
    assert _check(tmp_path / "e", "n/a") == "warning (backup has not run yet)"


def test_dead_timer_fails_even_when_backup_is_stale_or_never_ran(tmp_path):
    """B1: the timer probe comes first; a dead timer must not read as a mere warning."""
    ran = _fmt(datetime.now(timezone.utc) - timedelta(hours=80))
    for i, timer in enumerate(("inactive", "failed")):
        assert _check(tmp_path / f"s{i}", ran, stamp_age=72, timer=timer) == f"failed (backup timer {timer})"
        assert _check(tmp_path / f"n{i}", "", timer=timer) == f"failed (backup timer {timer})"
        assert _check(tmp_path / f"x{i}", ran, "2", timer=timer) == f"failed (backup timer {timer})"
    # an active timer keeps the existing warnings
    assert _check(tmp_path / "w", ran, stamp_age=72) == "warning (last successful backup 72h ago)"


def test_script_touches_success_stamp_only_after_backup(tmp_path):
    ctx = make(tmp_path)
    backup.ScriptStep().apply(ctx)
    text = backup._script_path(tmp_path).read_text()
    stamp = str(backup.success_stamp(tmp_path))
    assert stamp in text and "exec " not in text
    assert text.index(" backup ") < text.index("\ntouch ")
    assert "set -eu" in text  # a failed restic exits before the touch


def test_alias_unattended_host_key_handling(tmp_path):
    ctx = make(tmp_path)
    backup.SshAliasStep().apply(ctx)
    conf = (tmp_path / ".ssh/config.d/lmf-backup.conf").read_text()
    for line in ("StrictHostKeyChecking accept-new", "BatchMode yes", "ConnectTimeout 30",
                 "UserKnownHostsFile ~/.ssh/known_hosts.d/lmf-backup"):
        assert line in conf
    assert (tmp_path / ".ssh/known_hosts.d").stat().st_mode & 0o777 == 0o700


def test_symlinked_ssh_config_preserved(tmp_path):
    ctx = make(tmp_path)
    dots = tmp_path / "dots"
    dots.mkdir()
    orig = "Host box\n    User bob\n"
    (dots / "ssh_config").write_text(orig)
    (tmp_path / ".ssh").mkdir()
    link = tmp_path / ".ssh" / "config"
    link.symlink_to(dots / "ssh_config")
    assert backup.SshAliasStep().apply(ctx).state == "installed"
    assert link.is_symlink()
    text = (dots / "ssh_config").read_text()
    assert text.count(backup.INCLUDE) == 1 and text.endswith(orig)
    assert (dots / "ssh_config").stat().st_mode & 0o777 == 0o600


def test_password_wrong_mode_skips_script_and_timer(tmp_path):
    """I1"""
    ctx = make(tmp_path)
    pw = ctx.cfg.secrets["backup_password"].path
    pw.chmod(0o644)
    rows = run_all(ctx)
    want = "skipped (secret backup_password mode 644, need 600)"
    assert row(rows, "backup script").state == want
    assert row(rows, "backup timer").state == want
    assert not backup._script_path(tmp_path).exists()
    assert pw.stat().st_mode & 0o777 == 0o644


def _rclone_zip(arch, body=b"#!/bin/sh\necho rclone\n"):
    import io
    import zipfile
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(f"rclone-v1.2.3-linux-{arch}/rclone", body)
        z.writestr(f"rclone-v1.2.3-linux-{arch}/README.txt", "x")
    return buf.getvalue()


def make_rclone(tmp_path, blob, sha=None):
    import dataclasses
    ctx = make(tmp_path, runner=CurlRunner(blob=blob))
    b = dataclasses.replace(ctx.cfg.backup, transport="rclone", rclone_version="1.2.3",
                            rclone_sha256=sha or hashlib.sha256(blob).hexdigest())
    cfg = dataclasses.replace(ctx.cfg, backup=b)
    return Ctx(cfg, tmp_path, ctx.runner, dry=False)


def test_rclone_step_only_for_rclone_transport(tmp_path):
    assert not any(isinstance(s, backup.RcloneStep) for s in backup.backup_steps(make(tmp_path).cfg))
    ctx = make_rclone(tmp_path, b"x")
    assert any(isinstance(s, backup.RcloneStep) for s in backup.backup_steps(ctx.cfg))


@pytest.mark.skipif(platform.machine() not in ("x86_64", "aarch64"), reason="arch")
def test_rclone_download_verified(tmp_path):
    blob = _rclone_zip(backup.ARCHES[platform.machine()])
    ctx = make_rclone(tmp_path, blob, sha="0" * 64)
    assert backup.RcloneStep().apply(ctx).state == "failed (checksum)"
    assert not (tmp_path / ".local/bin/rclone").exists()
    ctx = make_rclone(tmp_path, blob)
    assert backup.RcloneStep().plan(ctx).state.startswith("would change: install rclone 1.2.3")
    assert backup.RcloneStep().apply(ctx).state == "installed"
    p = tmp_path / ".local/bin/rclone"
    assert p.read_bytes() == b"#!/bin/sh\necho rclone\n" and (p.stat().st_mode & 0o777) == 0o755
    n = len(ctx.runner.calls)
    assert backup.RcloneStep().apply(ctx).state == "unchanged"
    assert len(ctx.runner.calls) == n
    assert "downloads.rclone.org/v1.2.3/" in ctx.runner.calls[0][-1]


@pytest.mark.skipif(platform.machine() not in ("x86_64", "aarch64"), reason="arch")
def test_rclone_zip_without_binary_fails(tmp_path):
    import io
    import zipfile
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("other/file", "x")
    assert backup.RcloneStep().apply(make_rclone(tmp_path, buf.getvalue())).state == "failed (corrupt archive)"


def test_rclone_script_uses_alias_through_rclone(tmp_path):
    ctx = make_rclone(tmp_path, b"x")
    assert backup.ScriptStep().apply(ctx).state == "installed"
    s = (tmp_path / ".local/bin/lmf-backup.sh").read_text()
    assert "REPO=rclone:lmfbackup:/srv/backup/example" in s
    assert "sftp:lmf-backup" not in s
    assert f"-o rclone.program={tmp_path}/.local/bin/rclone" in s
    assert "RCLONE_CONFIG_LMFBACKUP_SSH='ssh lmf-backup'" in s
    assert "RCLONE_CONFIG_LMFBACKUP_SHELL_TYPE=none" in s
    assert "TOPSECRETPW" not in s
    out = subprocess.run(["sh", "-n", str(tmp_path / ".local/bin/lmf-backup.sh")], capture_output=True)
    assert out.returncode == 0, out.stderr


def test_sftp_script_has_no_rclone(tmp_path):
    ctx = make(tmp_path)
    backup.ScriptStep().apply(ctx)
    s = (tmp_path / ".local/bin/lmf-backup.sh").read_text()
    # (tmp_path itself contains the test name, so check rclone-specific markers)
    assert "RCLONE_" not in s and "rclone.program" not in s and "set -eu\nREPO=" in s
