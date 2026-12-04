"""CLI tests: real git (local bare repos), real files under tmp home, RecordingRunner for the rest."""
import subprocess
from pathlib import Path

import pytest

from features.floor_setup import floor_setup
from features.floor_setup.core import RecordingRunner
from features.floor_setup.state import read_role, write_role

SENTINEL = "SENTINEL-SECRET"


def git(cwd, *args):
    subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True)


def make_origin(tmp_path, name):
    origin = tmp_path / f"{name}.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True)
    work = tmp_path / f"{name}-work"
    subprocess.run(["git", "clone", "-q", str(origin), str(work)], check=True, capture_output=True)
    git(work, "checkout", "-q", "-b", "main")
    (work / "Dockerfile").write_text("FROM scratch\n")
    git(work, "add", ".")
    git(work, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "-m", "init")
    git(work, "push", "-q", "origin", "main")
    return origin


TEMPLATE = """
[instance]
name = "example"
host_name = "floor-host"
host_ip = "192.0.2.10"

[[repo]]
name = "vault"
url = "{vault}"
path = "~/vault"
branch = "main"
follow = "ff-only"

[[repo]]
name = "cockpit"
url = "{cockpit}"
path = "~/cockpit"
branch = "main"
follow = "none"

[[operator]]
name = "alice"
tls_port = 59443
upstream = "cockpit"
htpasswd_secret = "alice_htpasswd"

[[secret]]
name = "alice_htpasswd"
path = "~/sec/alice.htpasswd"

[[secret]]
name = "backup_password"
path = "~/sec/backup_password"

[[service]]
name = "surfacing"
class = "writer"
kind = "timer"
repo = "vault"
workdir = "."
command = "python3 surface.py"
schedule = "*:0/15"

[[service]]
name = "webhook"
class = "standby"
kind = "unit"
repo = "vault"
workdir = "."
command = "python3 webhook.py"

[[service]]
name = "cockpit"
class = "standby"
kind = "container"
repo = "cockpit"
command = "serve"
[service.container]
build_repo = "cockpit"
dockerfile = "Dockerfile"
internal_port = 8080

[commit]
writes_committed = true
push_path_configured = true
{backup}
"""

BACKUP = """
[backup]
target_host = "{host}"
target_user = "backup"
target_path = "/srv/backup/example"
paths = ["~/vault"]
schedule = "daily"
password_secret = "backup_password"
restic_version = "0.0.0"
restic_sha256 = "{sha}"
"""


@pytest.fixture
def world(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    sec = home / "sec"
    sec.mkdir()
    for n in ("alice.htpasswd", "backup_password"):
        (sec / n).write_text(SENTINEL + "\n")
        (sec / n).chmod(0o600)
    cfgp = tmp_path / "floor.toml"

    def write(backup_host=None):
        b = BACKUP.format(host=backup_host, sha="0" * 64) if backup_host else ""
        cfgp.write_text(TEMPLATE.format(
            vault=make_origin(tmp_path, "vault") if not (tmp_path / "vault.git").exists() else tmp_path / "vault.git",
            cockpit=tmp_path / "cockpit.git" if (tmp_path / "cockpit.git").exists() else make_origin(tmp_path, "cockpit"),
            backup=b))
    write()
    return {"home": home, "cfg": cfgp, "write": write, "tmp": tmp_path}


def cli(world, *args, runner=None):
    return floor_setup.main([*args, "--config", str(world["cfg"])],
                            runner=runner or RecordingRunner(), home=world["home"])


PODMAN = {
    ("systemctl", "--user", "is-enabled", "podman.socket"): subprocess.CompletedProcess([], 0, "enabled\n", ""),
    ("systemctl", "--user", "is-active", "podman.socket"): subprocess.CompletedProcess([], 0, "active\n", ""),
    ("systemctl", "--user", "is-enabled", "podman-restart.service"):
        subprocess.CompletedProcess([], 0, "enabled\n", ""),
}
ACTIVE = {
    ("systemctl", "--user", "is-active", "lmf-example-webhook.service"):
        subprocess.CompletedProcess([], 0, "active\n", ""),
    ("systemctl", "--user", "is-enabled", "lmf-example-webhook.service"):
        subprocess.CompletedProcess([], 0, "enabled\n", ""),
    **PODMAN,
}


def test_default_command_is_plan_and_changes_nothing(world, capsys):
    r = RecordingRunner()
    assert floor_setup.main(["--config", str(world["cfg"])], runner=r, home=world["home"]) == 0
    assert r.mutating_calls() == []
    assert not (world["home"] / ".config" / "systemd").exists()
    assert not (world["home"] / "vault").exists()
    out = capsys.readouterr().out
    assert "piece" in out and "would change" in out


def test_apply_then_apply_is_noop(world, capsys):
    r = RecordingRunner(responses=ACTIVE)
    assert cli(world, "apply", runner=r) == 0
    assert (world["home"] / ".config/systemd/user/lmf-example-webhook.service").exists()
    assert (world["home"] / "vault" / ".git").exists()
    capsys.readouterr()
    r.calls.clear()
    assert cli(world, "apply", runner=r) == 0
    assert r.mutating_calls() == []
    rows = [l.split("|") for l in capsys.readouterr().out.splitlines() if "|" in l]
    states = {a.strip(): b.strip() for a, b, *_ in rows}
    for piece, st in states.items():
        if piece.startswith(("repo ", "venv ", "tls", "unit ", "service ", "container ", "nginx", "containers up")):
            assert st in ("unchanged", "running") or st.startswith(("stopped (writer", "warning")), (piece, st)
    # apply never started the writer, only reported it
    assert not any("surfacing" in " ".join(c) and ("start" in c or "enable" in c) for c in r.calls)
    assert read_role(world["home"]) == "standby"


def with_published_container(txt, port):
    """A second, non-upstream container that publishes `port` (an operator
    upstream may not publish: it would bypass its TLS front)."""
    return txt + f'''
[[service]]
name = "metrics"
class = "standby"
kind = "container"
repo = "cockpit"
command = "serve"
port = {port}
[service.container]
build_repo = "cockpit"
dockerfile = "Dockerfile"
internal_port = 8081
'''


def free_port():
    import socket
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


EARLIER = ("repo ", "venv ", "tls", "unit ", "service ", "systemd")


def table(out):
    rows = [l.split("|") for l in out.splitlines() if "|" in l]
    return {a.strip(): b.strip() for a, b, *_ in rows}


def test_resume_after_partial_failure(world, capsys):
    fail = subprocess.CompletedProcess([], 1, "", "boom")
    r = RecordingRunner(responses={**ACTIVE, ("podman", "build"): fail})
    assert cli(world, "apply", runner=r) == 1
    out = capsys.readouterr().out
    assert "container cockpit" in out and "failed (build: boom)" in out
    r2 = RecordingRunner(responses=ACTIVE)
    assert cli(world, "apply", runner=r2) == 0
    states = table(capsys.readouterr().out)
    for piece, st in states.items():
        if piece.startswith(EARLIER):
            assert st in ("unchanged", "running") or st.startswith("stopped (writer"), (piece, st)
    muts = r2.mutating_calls()
    assert len(muts) == 2, muts
    assert muts[0][:2] == ["podman", "build"]
    assert "up" in muts[1] and muts[1][0] == "docker-compose"
    assert not any(c[:2] == ["git", "clone"] for c in r2.calls)


def test_dirty_repo_does_not_block_dependents(world, capsys):
    assert cli(world, "apply", runner=RecordingRunner(responses=ACTIVE)) == 0
    (world["home"] / "vault" / "Dockerfile").write_text("edited\n")
    capsys.readouterr()
    assert cli(world, "apply", runner=RecordingRunner(responses=ACTIVE)) == 0
    states = table(capsys.readouterr().out)
    assert states["repo vault"] == "skipped (dirty tree)"
    assert states["unit webhook"] == "unchanged"
    assert states["service webhook"] == "running"


def test_failed_repo_row_names_the_cause(world, capsys):
    txt = world["cfg"].read_text().replace(str(world["tmp"] / "vault.git"), str(world["tmp"] / "nope.git"))
    world["cfg"].write_text(txt)
    cli(world, "apply")
    states = table(capsys.readouterr().out)
    assert states["unit webhook"].startswith("skipped (blocked: repo vault failed (clone")


def test_own_port_is_not_in_use_on_second_apply(world, capsys):
    import socket
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    world["cfg"].write_text(world["cfg"].read_text().replace(
        'command = "python3 webhook.py"', f'command = "python3 webhook.py"\nport = {port}'))
    assert cli(world, "apply", runner=RecordingRunner(responses=ACTIVE)) == 0
    held = socket.socket()
    held.bind(("0.0.0.0", port))
    held.listen()
    try:
        r = RecordingRunner(responses={**ACTIVE, (
            "systemctl", "--user", "show", "-p", "MainPID", "lmf-example-webhook.service"):
            subprocess.CompletedProcess([], 0, "MainPID=4242\n", "")})
        capsys.readouterr()
        assert cli(world, "apply", runner=r) == 0
    finally:
        held.close()
    out = capsys.readouterr().out
    assert "in use" not in out
    assert table(out)["service webhook"] == "running"
    assert r.mutating_calls() == []


def test_compose_falls_back_to_podman_compose(world):
    r = RecordingRunner(responses={
        **ACTIVE,
        ("docker-compose", "--version"): subprocess.CompletedProcess([], 127, "", "no"),
        ("podman", "compose", "--version"): subprocess.CompletedProcess([], 0, "x", ""),
    })
    assert cli(world, "apply", runner=r) == 0
    ups = [c for c in r.mutating_calls() if "up" in c]
    assert ups and ups[0][:2] == ["podman", "compose"]


def test_config_error_exits_2_before_any_change(world, capsys):
    world["cfg"].write_text("[instance]\nname = 'x'\n")
    r = RecordingRunner()
    assert cli(world, "apply", runner=r) == 2
    assert r.calls == []
    assert not (world["home"] / ".config").exists()
    assert "config error" in capsys.readouterr().err


def test_missing_config_file_exits_2(world):
    world["cfg"].unlink()
    assert cli(world, "plan") == 2


def test_missing_tool_is_preflight_error_exit_2(world, capsys):
    r = RecordingRunner(responses={("podman", "--version"): subprocess.CompletedProcess([], 127, "", "x")})
    assert cli(world, "apply", runner=r) == 2
    assert not (world["home"] / "vault").exists()
    assert "podman" in capsys.readouterr().out


def test_missing_secret_blocks_service_and_keeps_both_rows(world, capsys):
    (world["home"] / "sec" / "alice.htpasswd").unlink()
    (world["home"] / "sec" / "backup_password").unlink()
    world["write"]()
    # secrets only gate services that name them; give the unit one
    txt = world["cfg"].read_text().replace(
        'command = "python3 webhook.py"', 'command = "python3 webhook.py"\nsecrets = ["alice_htpasswd"]')
    world["cfg"].write_text(txt)
    assert cli(world, "apply") == 0
    out = capsys.readouterr().out
    assert "skipped (missing secret alice_htpasswd)" in out
    assert "skipped (blocked by preflight)" in out


def test_failed_clone_blocks_dependent_services(world, capsys):
    txt = world["cfg"].read_text().replace(str(world["tmp"] / "vault.git"), str(world["tmp"] / "nope.git"))
    world["cfg"].write_text(txt)
    assert cli(world, "apply") == 1
    out = capsys.readouterr().out
    assert "failed (clone" in out
    assert not (world["home"] / ".config/systemd/user/lmf-example-webhook.service").exists()
    assert "skipped (blocked: repo vault failed" in out


def test_report_never_contains_secret_content(world, capsys):
    for cmd in ("plan", "apply", "check"):
        cli(world, cmd)
    cap = capsys.readouterr()
    assert SENTINEL not in cap.out and SENTINEL not in cap.err


def test_start_writers_cli_requires_flag(world, capsys):
    cli(world, "apply")
    capsys.readouterr()
    r = RecordingRunner()
    assert cli(world, "start-writers", runner=r) == 1
    assert "--i-am-the-host" in capsys.readouterr().out
    assert r.mutating_calls() == []
    assert read_role(world["home"]) == "standby"


def test_start_writers_with_flag_then_check_flows_end_to_end(world, capsys):
    ok = subprocess.CompletedProcess([], 0, "active\n", "")
    r = RecordingRunner(responses={("systemctl", "--user", "is-active"): ok})
    cli(world, "apply", runner=r)
    assert cli(world, "start-writers", "--i-am-the-host", runner=r) == 0
    assert read_role(world["home"]) == "host"
    assert any(c[-2:] == ["--now", "lmf-example-surfacing.timer"] for c in r.calls)


def test_check_is_read_only_and_reports_inactive_writer_on_host(world, capsys):
    cli(world, "apply")
    write_role(world["home"], "host")
    capsys.readouterr()
    before = sorted(str(p) for p in world["home"].rglob("*"))
    r = RecordingRunner()   # is-active returns empty: writer not running
    assert cli(world, "check", runner=r) == 1
    out = capsys.readouterr().out
    assert "failed (writer not running but role is host)" in out
    assert "failed (port 59443 not answering)" in out
    assert "role" in out
    assert r.mutating_calls() == []
    assert sorted(str(p) for p in world["home"].rglob("*")) == before
    assert any(c[:3] == ["docker-compose", "-p", "lmf-example"] and c[3] == "ps" for c in r.calls)


def test_check_container_running_row(world, capsys):
    cli(world, "apply")
    capsys.readouterr()
    r = RecordingRunner(responses={("docker-compose", "-p"): subprocess.CompletedProcess(
        [], 0, "lmf-example_cockpit_1   serve   Up 3 minutes\n", "")})
    cli(world, "check", runner=r)
    assert table(capsys.readouterr().out)["container cockpit"] == "running"


def test_backup_to_this_host_is_refused(world, capsys):
    world["write"]("floor-host")
    r = RecordingRunner()
    assert cli(world, "apply", runner=r) == 1
    out = capsys.readouterr().out
    assert "failed (backup target is this host)" in out
    assert not any("restic" in " ".join(c) for c in r.mutating_calls())
    world["write"]("192.0.2.10")
    assert cli(world, "check") == 1
    assert "backup target is this host" in capsys.readouterr().out


def test_warning_does_not_fail_exit(world):
    # linger is not enabled under RecordingRunner: a warning row, exit stays 0
    assert cli(world, "plan") == 0


def test_check_healthy_standby_exits_0(world, capsys):
    """A writer's port is not probed on a standby; a container's published port is."""
    import socket
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    s.listen()
    tls_port = s.getsockname()[1]
    c = socket.socket()
    c.bind(("127.0.0.1", 0))
    c.listen()
    cport = c.getsockname()[1]
    txt = world["cfg"].read_text().replace("59443", str(tls_port))
    wport = free_port()
    txt = txt.replace('command = "python3 surface.py"', f'command = "python3 surface.py"\nport = {wport}')
    txt = with_published_container(txt, cport)
    world["cfg"].write_text(txt)
    try:
        cli(world, "apply", runner=RecordingRunner(responses=ACTIVE))
        capsys.readouterr()
        r = RecordingRunner(responses={**ACTIVE, ("docker-compose", "-p"): subprocess.CompletedProcess(
            [], 0, "lmf-example_cockpit_1   serve   Up 3 minutes\nlmf-example_metrics_1   serve   Up 3 minutes\n", "")})
        assert cli(world, "check", runner=r) == 0
        out = capsys.readouterr().out
        assert str(wport) not in out
        assert table(out)[f"port {cport}"] == "running"
    finally:
        s.close()
        c.close()


def test_check_probes_published_container_port_and_reports_closed(world, capsys):
    cport = free_port()
    world["cfg"].write_text(with_published_container(world["cfg"].read_text(), cport))
    cli(world, "apply", runner=RecordingRunner(responses=ACTIVE))
    capsys.readouterr()
    r = RecordingRunner(responses={**ACTIVE, ("docker-compose", "-p"): subprocess.CompletedProcess(
        [], 0, "lmf-example_cockpit_1   serve   Up 3 minutes\nlmf-example_metrics_1   serve   Up 3 minutes\n", "")})
    assert cli(world, "check", runner=r) == 1
    assert table(capsys.readouterr().out)[f"port {cport}"] == f"failed (port {cport} not answering)"


# ---- final fix wave -------------------------------------------------------

def test_htpasswd_wrong_mode_skips_front_end_to_end(world, capsys):
    """I1: apply exits 0, the front is skipped with the mode reason and never started."""
    (world["home"] / "sec" / "alice.htpasswd").chmod(0o644)
    r = RecordingRunner(responses=ACTIVE)
    assert cli(world, "apply", runner=r) == 0
    states = table(capsys.readouterr().out)
    assert states["nginx alice"] == "skipped (secret alice_htpasswd mode 644, need 600)"
    assert states["secret alice_htpasswd"].startswith("skipped (secret alice_htpasswd mode 644")
    assert not any("nginx-alice" in " ".join(c) for c in r.mutating_calls())
    assert (world["home"] / "sec" / "alice.htpasswd").stat().st_mode & 0o777 == 0o644


def test_podman_units_enabled_first_apply_only_and_not_by_plan(world):
    """I3"""
    bare = RecordingRunner(responses={k: v for k, v in ACTIVE.items() if k not in PODMAN})
    cli(world, "plan", runner=bare)
    assert bare.mutating_calls() == []
    cli(world, "apply", runner=bare)
    enabled = [c[3:] for c in bare.mutating_calls() if c[:3] == ["systemctl", "--user", "enable"]]
    assert ["--now", "podman.socket"] in enabled and ["podman-restart.service"] in enabled
    assert not any("surfacing" in " ".join(c) for c in bare.calls if "enable" in c)


class Boom(RecordingRunner):
    """The container build step blows up as a real OSError would."""
    def run(self, argv, **kw):
        if argv[:2] == ["podman", "build"]:
            raise PermissionError(13, "Permission denied", "/secret/path")
        return super().run(argv, **kw)


def test_step_exception_becomes_failed_row_and_table_prints(world, capsys):
    """I6"""
    assert cli(world, "apply", runner=Boom(responses=ACTIVE)) == 1
    out = capsys.readouterr().out
    states = table(out)
    assert states["container cockpit"].startswith("failed (PermissionError")
    assert "piece" in out and "containers up" in states and "repo vault" in states


def test_undecodable_config_exits_2(world, capsys):
    world["cfg"].write_bytes(b"\xff\xfe\x00")
    assert cli(world, "plan") == 2
    assert "config error" in capsys.readouterr().err


def test_corrupt_state_file_warns_and_stop_writers_still_works(world, capsys):
    """M1"""
    cli(world, "apply", runner=RecordingRunner(responses=ACTIVE))
    sp = world["home"] / ".config/lmf/floor-state.toml"
    sp.parent.mkdir(parents=True, exist_ok=True)
    sp.write_text("role = [")
    capsys.readouterr()
    assert cli(world, "check", runner=RecordingRunner(responses=ACTIVE)) in (0, 1)
    assert table(capsys.readouterr().out)["role"] == "warning (state file unreadable; treated as standby)"
    assert cli(world, "stop-writers", runner=RecordingRunner()) == 0
    assert "unreadable" in capsys.readouterr().out
    assert read_role(world["home"]) == "standby"
