"""Nightly restic backup from the service host to another machine over a
restricted sftp key. With `transport = "rclone"`, restic reaches the target
through rclone over the same ssh alias, for sftp servers restic cannot write
to (Windows OpenSSH: SSH_FX_BAD_MESSAGE on restic's file opens). This script never touches the receiving machine: it
only prints the authorized_keys line for the operator to install there.

Secrets: the restic password is passed by file (`--password-file`); its
content is never read, logged, or placed in argv or a unit file.
"""
from __future__ import annotations

import bz2
import hashlib
import os
import platform
import re
import shlex
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from string import Template

from features.floor_setup import preflight
from features.floor_setup.config import Config
from features.floor_setup.core import Ctx, Result
from features.floor_setup.units import (
    InvalidField, _clean, _is_active, _is_enabled,
    _q, _systemctl, unit_dir)

TEMPLATES = Path(__file__).parent / "templates"
ALIAS = "lmf-backup"
INCLUDE = "Include config.d/lmf-backup.conf"
ARCHES = {"x86_64": "amd64", "aarch64": "arm64"}
STALE_HOURS = 48
RCLONE_REMOTE = "lmfbackup"   # env-defined rclone remote; no rclone.conf is written


def success_stamp(home: Path) -> Path:
    """Touched by the backup script after a successful `restic backup`."""
    return home / ".local" / "state" / "lmf" / "backup-last-success"


def _bin(home: Path) -> Path:
    return home / ".local" / "bin" / "restic"


def _rclone_bin(home: Path) -> Path:
    return home / ".local" / "bin" / "rclone"


def _unit_base(cfg: Config) -> str:
    return f"lmf-{cfg.instance.name}-backup"


def _write_atomic(path: Path, data: bytes, mode: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def _ssh_dir(home: Path) -> Path:
    d = home / ".ssh"
    d.mkdir(parents=True, exist_ok=True)
    os.chmod(d, 0o700)
    return d


def _secret_problem(ctx: Ctx) -> str | None:
    """Why the restic password cannot be used (missing or not mode 600), else None."""
    return preflight.secret_problem(ctx.cfg, ctx.cfg.backup.password_secret)


class ResticStep:
    piece = "restic"

    def _wanted(self, ctx: Ctx) -> str:
        b = ctx.cfg.backup
        return f"{b.restic_version} {b.restic_sha256}"

    def _stamp(self, ctx: Ctx) -> Path:
        return ctx.home / ".local" / "share" / "lmf" / "restic.stamp"

    def _current(self, ctx: Ctx) -> bool:
        s = self._stamp(ctx)
        return _bin(ctx.home).is_file() and s.is_file() and s.read_text().strip() == self._wanted(ctx)

    def _arch(self) -> str | None:
        return ARCHES.get(platform.machine())

    def plan(self, ctx: Ctx) -> Result:
        if self._arch() is None:
            return Result(self.piece, f"failed (unsupported arch {platform.machine()})")
        if self._current(ctx):
            return Result(self.piece, "unchanged")
        return Result(self.piece, f"would change: install restic {ctx.cfg.backup.restic_version}")

    def apply(self, ctx: Ctx) -> Result:
        arch = self._arch()
        if arch is None:
            return Result(self.piece, f"failed (unsupported arch {platform.machine()})")
        if self._current(ctx):
            return Result(self.piece, "unchanged")
        b = ctx.cfg.backup
        ver = b.restic_version
        url = (f"https://github.com/restic/restic/releases/download/v{ver}/"
               f"restic_{ver}_linux_{arch}.bz2")
        with tempfile.TemporaryDirectory() as scratch:
            dest = Path(scratch) / "restic.bz2"
            r = ctx.runner.run(["curl", "--fail", "-L", "-o", str(dest), url])
            if r.returncode != 0:
                return Result(self.piece, f"failed (download rc {r.returncode})")
            if not dest.is_file():
                return Result(self.piece, "failed (download produced no file)")
            blob = dest.read_bytes()
        if hashlib.sha256(blob).hexdigest() != b.restic_sha256.lower():
            return Result(self.piece, "failed (checksum)")
        try:
            data = bz2.decompress(blob)
        except (OSError, ValueError):
            return Result(self.piece, "failed (corrupt archive)")
        _write_atomic(_bin(ctx.home), data, 0o755)
        _write_atomic(self._stamp(ctx), (self._wanted(ctx) + "\n").encode(), 0o644)
        return Result(self.piece, "installed")


class RcloneStep:
    """Installs the pinned rclone binary (only when transport = "rclone")."""
    piece = "rclone"

    def _wanted(self, ctx: Ctx) -> str:
        b = ctx.cfg.backup
        return f"{b.rclone_version} {b.rclone_sha256}"

    def _stamp(self, ctx: Ctx) -> Path:
        return ctx.home / ".local" / "share" / "lmf" / "rclone.stamp"

    def _current(self, ctx: Ctx) -> bool:
        s = self._stamp(ctx)
        return (_rclone_bin(ctx.home).is_file() and s.is_file()
                and s.read_text().strip() == self._wanted(ctx))

    def plan(self, ctx: Ctx) -> Result:
        if ARCHES.get(platform.machine()) is None:
            return Result(self.piece, f"failed (unsupported arch {platform.machine()})")
        if self._current(ctx):
            return Result(self.piece, "unchanged")
        return Result(self.piece, f"would change: install rclone {ctx.cfg.backup.rclone_version}")

    def apply(self, ctx: Ctx) -> Result:
        arch = ARCHES.get(platform.machine())
        if arch is None:
            return Result(self.piece, f"failed (unsupported arch {platform.machine()})")
        if self._current(ctx):
            return Result(self.piece, "unchanged")
        b = ctx.cfg.backup
        ver = b.rclone_version
        name = f"rclone-v{ver}-linux-{arch}"
        url = f"https://downloads.rclone.org/v{ver}/{name}.zip"
        with tempfile.TemporaryDirectory() as scratch:
            dest = Path(scratch) / "rclone.zip"
            r = ctx.runner.run(["curl", "--fail", "-L", "-o", str(dest), url])
            if r.returncode != 0:
                return Result(self.piece, f"failed (download rc {r.returncode})")
            if not dest.is_file():
                return Result(self.piece, "failed (download produced no file)")
            blob = dest.read_bytes()
            if hashlib.sha256(blob).hexdigest() != b.rclone_sha256.lower():
                return Result(self.piece, "failed (checksum)")
            try:
                with zipfile.ZipFile(dest) as z:
                    data = z.read(f"{name}/rclone")
            except (OSError, KeyError, zipfile.BadZipFile):
                return Result(self.piece, "failed (corrupt archive)")
        _write_atomic(_rclone_bin(ctx.home), data, 0o755)
        _write_atomic(self._stamp(ctx), (self._wanted(ctx) + "\n").encode(), 0o644)
        return Result(self.piece, "installed")


def authorized_keys_line(ctx: Ctx) -> str:
    pub = (ctx.home / ".ssh" / "lmf-backup.pub").read_text().split()
    return f'restrict,command="internal-sftp" {pub[0]} {pub[1]} lmf-backup'


class KeyStep:
    piece = "backup key"

    def _key(self, ctx: Ctx) -> Path:
        return ctx.home / ".ssh" / "lmf-backup"

    def plan(self, ctx: Ctx) -> Result:
        if self._key(ctx).is_file():
            return Result(self.piece, "unchanged")
        return Result(self.piece, "would change: generate ed25519 key ~/.ssh/lmf-backup")

    def apply(self, ctx: Ctx) -> Result:
        key = self._key(ctx)
        state = "unchanged"
        if not key.is_file():
            _ssh_dir(ctx.home)
            r = ctx.runner.run(["ssh-keygen", "-t", "ed25519", "-N", "", "-f", str(key)])
            if r.returncode != 0 or not key.is_file():
                return Result(self.piece, f"failed (ssh-keygen rc {r.returncode})")
            state = "installed"
        try:
            line = authorized_keys_line(ctx)
        except (OSError, IndexError):
            return Result(self.piece, "failed (public key missing)")
        return Result(self.piece, state, f"install on the receiving machine: {line}")


def _with_include(text: str) -> str:
    """Insert the Include above the first Host/Match line (so it stays global and
    is above any `Host *`), or at the top if there is none. Nothing else changes."""
    lines = text.splitlines(keepends=True)
    if any(l.strip() == INCLUDE for l in lines):
        return text
    at = next((i for i, l in enumerate(lines)
               if re.match(r"\s*(Host|Match)\s", l, re.I)), None)
    if at is None:
        at = 0
    add = INCLUDE + "\n" + ("\n" if at == 0 and lines else "")
    if at > 0 and not lines[at - 1].endswith("\n"):
        add = "\n" + add
    return "".join(lines[:at]) + add + "".join(lines[at:])


class SshAliasStep:
    piece = "backup ssh alias"

    def _state(self, ctx: Ctx):
        b = ctx.cfg.backup
        d = ctx.home / ".ssh"
        conf = d / "config.d" / "lmf-backup.conf"
        want = Template((TEMPLATES / "ssh" / "alias.conf.tmpl").read_text()).substitute(
            host=_clean("host", b.target_host), user=_clean("user", b.target_user))
        cfgf = d / "config"
        old = cfgf.read_bytes().decode("utf-8", "surrogateescape") if cfgf.is_file() else ""
        new = _with_include(old)
        conf_stale = not conf.is_file() or conf.read_text() != want
        return conf, want, cfgf, old, new, conf_stale

    def plan(self, ctx: Ctx) -> Result:
        try:
            _, _, _, old, new, conf_stale = self._state(ctx)
        except InvalidField as e:
            return Result(self.piece, f"failed ({e})")
        if not conf_stale and old == new:
            return Result(self.piece, "unchanged")
        return Result(self.piece, "would change: write ~/.ssh/config.d/lmf-backup.conf and Include line")

    def apply(self, ctx: Ctx) -> Result:
        try:
            conf, want, cfgf, old, new, conf_stale = self._state(ctx)
        except InvalidField as e:
            return Result(self.piece, f"failed ({e})")
        if not conf_stale and old == new:
            return Result(self.piece, "unchanged")
        _ssh_dir(ctx.home)
        kh = ctx.home / ".ssh" / "known_hosts.d"
        kh.mkdir(parents=True, exist_ok=True)
        os.chmod(kh, 0o700)
        if conf_stale:
            _write_atomic(conf, want.encode(), 0o600)
            os.chmod(conf.parent, 0o700)
        if old != new or not cfgf.exists():
            # A symlinked config (dotfiles) keeps its link: write the target.
            target = Path(os.path.realpath(cfgf)) if cfgf.is_symlink() else cfgf
            _write_atomic(target, new.encode("utf-8", "surrogateescape"), 0o600)
        return Result(self.piece, "installed")


def _script_path(home: Path) -> Path:
    return home / ".local" / "bin" / "lmf-backup.sh"


def _script_text(ctx: Ctx) -> str:
    b = ctx.cfg.backup
    pw = ctx.cfg.secrets[b.password_secret].path
    restic = shlex.quote(str(_bin(ctx.home)))
    env = ""
    if b.transport == "rclone":
        # restic spawns `rclone serve restic --stdio`; rclone runs `ssh <alias> -s sftp`,
        # so the alias keeps owning the key, the user and host-key checking.
        restic += " -o rclone.program=" + shlex.quote(str(_rclone_bin(ctx.home)))
        r = f"RCLONE_CONFIG_{RCLONE_REMOTE.upper()}"
        env = ("export RCLONE_CONFIG=/dev/null"
               f" {r}_TYPE=sftp {r}_SSH={shlex.quote('ssh ' + ALIAS)} {r}_SHELL_TYPE=none\n")
        repo = f"rclone:{RCLONE_REMOTE}:{b.target_path}"
    else:
        repo = f"sftp:{ALIAS}:{b.target_path}"
    return Template((TEMPLATES / "backup.sh.tmpl").read_text()).substitute(
        env=env,
        restic=restic,
        repo=shlex.quote(repo),
        pwfile=shlex.quote(str(pw)),
        stamp=shlex.quote(str(success_stamp(ctx.home))),
        paths=" ".join(shlex.quote(str(p)) for p in b.paths))


class ScriptStep:
    piece = "backup script"

    def _go(self, ctx: Ctx, apply: bool) -> Result:
        problem = _secret_problem(ctx)
        if problem:
            return Result(self.piece, f"skipped ({problem})")
        p = _script_path(ctx.home)
        text = _script_text(ctx)
        if p.is_file() and p.read_text() == text and (p.stat().st_mode & 0o777) == 0o700:
            return Result(self.piece, "unchanged")
        if not apply:
            return Result(self.piece, "would change: write ~/.local/bin/lmf-backup.sh")
        _write_atomic(p, text.encode(), 0o700)
        return Result(self.piece, "installed")

    def plan(self, ctx: Ctx) -> Result:
        return self._go(ctx, False)

    def apply(self, ctx: Ctx) -> Result:
        return self._go(ctx, True)


class TimerStep:
    """Standby piece: writes the units, reloads once if changed, enables the timer."""
    piece = "backup timer"

    def _files(self, ctx: Ctx) -> dict[str, str]:
        base = _unit_base(ctx.cfg)
        desc = _clean("description", f"LMF {ctx.cfg.instance.name} backup")
        sched = _clean("schedule", ctx.cfg.backup.schedule)
        script = _clean("script path", str(_script_path(ctx.home)))
        return {
            base + ".service": Template((TEMPLATES / "systemd" / "backup.service").read_text())
            .substitute(description=desc, exec_start=_q(script)),
            base + ".timer": Template((TEMPLATES / "systemd" / "backup.timer").read_text())
            .substitute(description=desc, schedule=sched, service_unit=base + ".service"),
        }

    def _go(self, ctx: Ctx, apply: bool) -> Result:
        problem = _secret_problem(ctx)
        if problem:
            return Result(self.piece, f"skipped ({problem})")
        try:
            files = self._files(ctx)
        except InvalidField as e:
            return Result(self.piece, f"failed ({e})")
        d = unit_dir(ctx.home)
        stale = [n for n, t in files.items() if not (d / n).is_file() or (d / n).read_text() != t]
        timer = _unit_base(ctx.cfg) + ".timer"
        active, enabled = _is_active(ctx, timer), _is_enabled(ctx, timer)
        if not stale and active and enabled:
            return Result(self.piece, "running")
        if not apply:
            what = ([f"write {', '.join(stale)}"] if stale else []) + \
                   ([] if active and enabled else [f"enable --now {timer}"])
            return Result(self.piece, "would change: " + "; ".join(what))
        if stale:
            d.mkdir(parents=True, exist_ok=True)
            for n in stale:
                (d / n).write_text(files[n])
            r = _systemctl(ctx, "daemon-reload")
            if r.returncode != 0:
                return Result(self.piece, f"failed (daemon-reload rc {r.returncode})")
        if not (active and enabled) or stale:
            r = _systemctl(ctx, "enable", "--now", timer)
            if r.returncode != 0:
                return Result(self.piece, f"failed (systemctl enable rc {r.returncode})")
        return Result(self.piece, "running")

    def plan(self, ctx: Ctx) -> Result:
        return self._go(ctx, False)

    def apply(self, ctx: Ctx) -> Result:
        return self._go(ctx, True)


def backup_steps(cfg: Config) -> list:
    if cfg.backup is None:
        return []
    extra = [RcloneStep()] if cfg.backup.transport == "rclone" else []
    return [ResticStep(), *extra, KeyStep(), SshAliasStep(), ScriptStep(), TimerStep()]


_TS = re.compile(r"(\d{4}-\d{2}-\d{2}) (\d{2}:\d{2}:\d{2})(?:\s+(\S+))?")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _parse_ts(value: str) -> datetime | None:
    m = _TS.search(value)
    if not m:
        return None
    naive = datetime.strptime(f"{m.group(1)} {m.group(2)}", "%Y-%m-%d %H:%M:%S")
    if m.group(3) in (None, "UTC", "GMT", "Z"):
        return naive.replace(tzinfo=timezone.utc)
    return naive.astimezone()  # other zone names: treat as local time


def check_backup(ctx: Ctx) -> Result:
    """Read-only. The timer is probed first: a dead timer fails whatever the
    stamp says. Only with a live timer does staleness warn (decision 4: that
    gap is accepted)."""
    piece = "backup"
    if ctx.cfg.backup is None:
        return Result(piece, "skipped (no [backup] configured)")
    base = _unit_base(ctx.cfg)
    t = _systemctl(ctx, "is-active", base + ".timer")
    state = t.stdout.strip()
    if state in ("inactive", "failed"):
        return Result(piece, f"failed (backup timer {state})")
    r = _systemctl(ctx, "show", "-p", "ExecMainExitTimestamp", "-p", "ExecMainStatus",
                   base + ".service")
    props = dict(l.split("=", 1) for l in r.stdout.splitlines() if "=" in l)
    ran = _parse_ts(props.get("ExecMainExitTimestamp", "")) is not None
    status = props.get("ExecMainStatus", "0").strip() or "0"
    try:
        success = datetime.fromtimestamp(success_stamp(ctx.home).stat().st_mtime, timezone.utc)
    except OSError:
        success = None
    if success is None:
        if not ran:
            return Result(piece, "warning (backup has not run yet)")
        if status != "0":
            return Result(piece, f"warning (last backup exited {status}; no success recorded)")
        return Result(piece, "warning (no successful backup recorded)")
    hours = int((_now() - success).total_seconds() // 3600)
    if hours > STALE_HOURS:
        return Result(piece, f"warning (last successful backup {hours}h ago)")
    if ran and status != "0":
        return Result(piece, f"warning (last backup exited {status}; last success {hours}h ago)")
    return Result(piece, "running")
