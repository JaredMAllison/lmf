"""Container step tests: git is real (tmp repos); podman/docker-compose go through RecordingRunner."""
import subprocess
from dataclasses import replace
from pathlib import Path

import pytest
import yaml

from features.floor_setup import containers
from features.floor_setup.config import (
    Commit, Config, ContainerSpec, Instance, Operator, Repo, Secret, Service)
from features.floor_setup.core import Ctx, RecordingRunner


def CP(out="", rc=0):
    return subprocess.CompletedProcess([], rc, out, "")


PODMAN_OK = {
    ("systemctl", "--user", "is-enabled", "podman.socket"): CP("enabled\n"),
    ("systemctl", "--user", "is-active", "podman.socket"): CP("active\n"),
    ("systemctl", "--user", "is-enabled", "podman-restart.service"): CP("enabled\n"),
}


def git(repo, *args):
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


def make_repo(tmp_path):
    repo = tmp_path / "app"
    repo.mkdir()
    git(repo, "init", "-b", "main")
    git(repo, "config", "user.email", "a@example.invalid")
    git(repo, "config", "user.name", "alice")
    (repo / "Dockerfile").write_text("FROM scratch\n")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "init")
    return repo


def csvc(name, cls="standby", volumes=None):
    return Service(name, cls, "container", None, ".", "", None, False, {}, None, [], None,
                   ContainerSpec("app", "Dockerfile", 8080, volumes or []))


def make(tmp_path, services=None, operators=None, dirty=False, htpasswd=True, runner=None):
    tmp_path.mkdir(parents=True, exist_ok=True)
    repo = make_repo(tmp_path)
    if dirty:
        (repo / "Dockerfile").write_text("FROM scratch\n# edit\n")
    sec = tmp_path / "sec"
    sec.mkdir()
    if htpasswd:
        (sec / "htp").write_text("alice:$apr1$SECRETHASH\n")
        (sec / "htp").chmod(0o600)
    cfg = Config(
        instance=Instance("t", "h.example", "192.0.2.10"),
        repos=[Repo("app", "u", repo, "main", "ff-only", None)],
        operators=operators if operators is not None else [Operator("alice", 9443, "web", "htp")],
        services=services if services is not None else [csvc("web", volumes=["~/data:/data"])],
        secrets={"htp": Secret("htp", sec / "htp")},
        backup=None, commit=Commit(True, True))
    return Ctx(cfg, tmp_path, runner or RecordingRunner(responses=PODMAN_OK), dry=False)


def run_all(ctx, blocked=None, apply=True):
    steps = containers.container_steps(ctx.cfg, blocked or set())
    return {s.piece: (s.apply(ctx) if apply else s.plan(ctx)) for s in steps}


def compose(tmp_path):
    return (tmp_path / ".config/lmf/compose/compose.yml").read_text()


def test_compose_renders_services_and_one_nginx_per_operator(tmp_path):
    ctx = make(tmp_path, [csvc("web", volumes=["~/data:/data"]), csvc("api")],
               [Operator("alice", 9443, "web", "htp"), Operator("bob", 9444, "api", "htp")])
    run_all(ctx)
    text = compose(tmp_path)
    doc = yaml.safe_load(text)
    assert doc["name"] == "lmf-t"
    assert set(doc["services"]) == {"web", "api", "nginx-alice", "nginx-bob"}
    assert "9443:8443" in doc["services"]["nginx-alice"]["ports"]
    assert "9444:8443" in doc["services"]["nginx-bob"]["ports"]
    assert f"{tmp_path}/data:/data" in doc["services"]["web"]["volumes"]
    for s in doc["services"].values():
        assert "host.containers.internal:host-gateway" in s["extra_hosts"]
    assert "host.docker.internal" not in text
    assert (tmp_path / ".config/lmf/nginx/alice.conf").is_file()
    assert (tmp_path / ".config/lmf/nginx/bob.conf").is_file()


def test_nginx_conf_has_tls_and_basic_auth(tmp_path):
    ctx = make(tmp_path)
    run_all(ctx)
    conf = (tmp_path / ".config/lmf/nginx/alice.conf").read_text()
    assert "ssl_certificate" in conf
    assert "auth_basic_user_file" in conf
    assert "proxy_pass http://web:8080" in conf
    assert "server_name h.example" in conf
    assert "$host" in conf and "$$" not in conf


def test_build_from_committed_ref_only(tmp_path):
    ctx = make(tmp_path, dirty=True)
    rows = run_all(ctx)
    assert rows["container web"].state == "skipped (dirty tree)"
    assert not [c for c in ctx.runner.calls if c[:2] == ["podman", "build"]]
    assert "web" not in yaml.safe_load(compose(tmp_path))["services"]

    clean = tmp_path / "c"
    clean.mkdir()
    ctx = make(clean)
    rows = run_all(ctx)
    assert rows["container web"].state == "installed"
    build = [c for c in ctx.runner.calls if c[:2] == ["podman", "build"]]
    assert len(build) == 1
    sha = subprocess.run(["git", "-C", str(clean / "app"), "rev-parse", "main"], check=True,
                         capture_output=True, text=True).stdout.strip()
    archive = [c for c in ctx.runner.calls
               if c[:3] == ["git", "-C", str(clean / "app")] and "archive" in c]
    assert archive and archive[0][-1] == sha  # the resolved commit, not the branch name
    # context is the exported scratch copy, never the working tree
    assert str(clean / "app") not in " ".join(build[0])


def test_secret_mounted_read_only(tmp_path):
    ctx = make(tmp_path)
    run_all(ctx)
    vols = yaml.safe_load(compose(tmp_path))["services"]["nginx-alice"]["volumes"]
    htp = [v for v in vols if v.endswith("/etc/nginx/htpasswd:ro")]
    assert htp == [f"{tmp_path}/sec/htp:/etc/nginx/htpasswd:ro"]
    assert all(v.endswith(":ro") for v in vols)
    assert "SECRETHASH" not in compose(tmp_path)
    assert "SECRETHASH" not in "".join(map(str, ctx.runner.calls))


def test_unchanged_when_compose_and_refs_identical(tmp_path):
    ctx = make(tmp_path)
    run_all(ctx)
    assert any(c[:1] == ["docker-compose"] and "up" in c for c in ctx.runner.calls)
    ctx.runner.calls.clear()
    rows = run_all(ctx)
    assert ctx.runner.mutating_calls() == []
    assert rows["container web"].state == "unchanged"
    assert rows["compose"].state == "unchanged"


def test_plan_writes_nothing_and_builds_nothing(tmp_path):
    ctx = make(tmp_path)
    rows = run_all(ctx, apply=False)
    assert rows["container web"].state.startswith("would change")
    assert rows["compose"].state.startswith("would change")
    assert ctx.runner.mutating_calls() == []
    assert not (tmp_path / ".config/lmf").exists()


def test_writer_container_never_started(tmp_path):
    ctx = make(tmp_path, [csvc("web"), csvc("eng", cls="writer")])
    rows = run_all(ctx)
    assert rows["container eng"].state == "failed (writer containers not supported; use kind unit or timer)"
    up = [c for c in ctx.runner.calls if "up" in c and c[0] == "docker-compose"][0]
    assert "eng" not in up and "web" in up and "nginx-alice" in up
    assert "eng" not in yaml.safe_load(compose(tmp_path))["services"]


def test_blocked_service_and_front_skipped(tmp_path):
    ctx = make(tmp_path)
    rows = run_all(ctx, blocked={"web"})
    assert rows["container web"].state == "skipped (blocked by preflight)"
    assert rows["nginx alice"].state.startswith("skipped")
    assert not [c for c in ctx.runner.calls if c[:2] == ["podman", "build"]]
    assert not [c for c in ctx.runner.calls if c[0] == "docker-compose"]


def test_front_skipped_when_htpasswd_missing(tmp_path):
    ctx = make(tmp_path, htpasswd=False)
    rows = run_all(ctx)
    assert rows["nginx alice"].state == "skipped (missing secret htp)"
    assert "nginx-alice" not in yaml.safe_load(compose(tmp_path))["services"]


def test_compose_env_points_at_podman_socket(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_RUNTIME_DIR", "/run/user/4242")
    seen = {}

    class R(RecordingRunner):
        def run(self, argv, **kw):
            if argv[0] == "docker-compose":
                seen["env"] = kw.get("env")
            return super().run(argv, **kw)

    ctx = make(tmp_path)
    ctx.runner.__class__ = R
    run_all(ctx)
    assert seen["env"]["DOCKER_HOST"] == "unix:///run/user/4242/podman/podman.sock"


def test_container_secrets_env_file_and_env(tmp_path):
    svc = Service("web", "standby", "container", None, ".", "", None, False, {"MODE": "x"},
                  "envf", ["tok"], None, ContainerSpec("app", "Dockerfile", 8080, []))
    ctx = make(tmp_path, [svc])
    sec = tmp_path / "sec"
    (sec / "tok").write_text("SENTINEL-TOKEN-1\n")
    (sec / "envf").write_text("KEY=SENTINEL-ENV-2\n")
    ctx.cfg.secrets["tok"] = Secret("tok", sec / "tok")
    ctx.cfg.secrets["envf"] = Secret("envf", sec / "envf")
    run_all(ctx)
    text = compose(tmp_path)
    web = yaml.safe_load(text)["services"]["web"]
    assert f"{sec}/tok:/run/secrets/tok:ro" in web["volumes"]
    assert web["env_file"] == [f"{sec}/envf"]
    assert web["environment"] == {"MODE": "x"}
    assert "SENTINEL" not in text
    assert "SENTINEL" not in "".join(map(str, ctx.runner.calls))


def test_nginx_main_conf_runs_workers_as_root_and_is_mounted(tmp_path):
    ctx = make(tmp_path, [csvc("web")], [Operator("alice", 9443, "web", "htp"),
                                          Operator("bob", 9444, "web", "htp")])
    run_all(ctx)
    main = (tmp_path / ".config/lmf/nginx/nginx.conf").read_text()
    assert "user root;" in main
    assert "include /etc/nginx/conf.d/*.conf;" in main
    doc = yaml.safe_load(compose(tmp_path))["services"]
    for n in ("nginx-alice", "nginx-bob"):
        assert f"{tmp_path}/.config/lmf/nginx/nginx.conf:/etc/nginx/nginx.conf:ro" in doc[n]["volumes"]
        assert any(v.endswith("/etc/nginx/conf.d/default.conf:ro") for v in doc[n]["volumes"])


def _recreates(ctx):
    return [c for c in ctx.runner.calls if c[0] == "docker-compose" and "--force-recreate" in c]


def test_front_recreated_on_conf_or_cert_change_then_idempotent(tmp_path):
    ctx = make(tmp_path)
    run_all(ctx)
    assert not _recreates(ctx)
    # upstream port change alters only the nginx conf, not the compose text
    old = ctx.cfg.services[0]
    ctx.cfg.services[0] = Service(old.name, old.cls, old.kind, None, ".", "", None, False, {},
                                  None, [], None, ContainerSpec("app", "Dockerfile", 9090, old.container.volumes))
    ctx.runner.calls.clear()
    run_all(ctx)
    rc = _recreates(ctx)
    assert len(rc) == 1 and rc[0][-1] == "nginx-alice"
    ctx.runner.calls.clear()
    run_all(ctx)
    assert ctx.runner.mutating_calls() == []
    # cert reissue
    crt = tmp_path / ".config/lmf/tls/server.crt"
    crt.parent.mkdir(parents=True)
    crt.write_text("new cert")
    ctx.runner.calls.clear()
    run_all(ctx)
    assert len(_recreates(ctx)) == 1
    ctx.runner.calls.clear()
    run_all(ctx)
    assert ctx.runner.mutating_calls() == []


def two_containers(tmp_path):
    return make(tmp_path, [csvc("web"), csvc("api")],
                [Operator("alice", 9443, "web", "htp")])


def test_failed_tls_skips_fronts_but_other_containers_come_up(tmp_path):
    ctx = two_containers(tmp_path)
    rows = {s.piece: s.apply(ctx) for s in containers.container_steps(ctx.cfg, set(), tls_failed=True)}
    assert rows["nginx alice"].state == "skipped (tls failed)"
    doc = yaml.safe_load(compose(tmp_path))
    assert set(doc["services"]) == {"web", "api"}
    assert rows["containers up"].state == "running"


def test_blocked_upstream_skips_front(tmp_path):
    ctx = two_containers(tmp_path)
    rows = {s.piece: s.apply(ctx) for s in containers.container_steps(ctx.cfg, {"web"})}
    assert rows["nginx alice"].state.startswith("skipped")
    assert set(yaml.safe_load(compose(tmp_path))["services"]) == {"api"}


def test_compose_cmd_falls_back_to_podman(tmp_path):
    import subprocess as sp
    ctx = two_containers(tmp_path)
    ctx.runner.responses[("docker-compose", "--version")] = sp.CompletedProcess([], 127, "", "")
    assert containers.compose_cmd(ctx) == ["podman", "compose"]


# ---- final fix wave -------------------------------------------------------

def _bind(ctx, **kw):
    """A standby container service with extra container/service options."""
    c = ContainerSpec("app", kw.get("dockerfile", "Dockerfile"), 8080, [],
                      kw.get("user"), kw.get("context"))
    return Service("web", "standby", "container", None, ".", "", None, False, kw.get("env", {}),
                   None, [], kw.get("port"), c)


def test_htpasswd_wrong_mode_skips_front_and_is_not_chmodded(tmp_path):
    """I1: an unreferenced-by-service secret still has to be mode 600."""
    ctx = make(tmp_path)
    htp = tmp_path / "sec" / "htp"
    htp.chmod(0o644)
    rows = run_all(ctx)
    assert rows["nginx alice"].state == "skipped (secret htp mode 644, need 600)"
    assert "nginx-alice" not in yaml.safe_load(compose(tmp_path))["services"]
    ups = [c for c in ctx.runner.calls if "up" in c]
    assert ups and all("nginx-alice" not in c for c in ups)
    assert htp.stat().st_mode & 0o777 == 0o644


def test_published_port_maps_to_internal_port(tmp_path):
    """I2: a container's `port` is reachable from the LAN."""
    ctx = make(tmp_path, [_bind(None, port=9100)])
    run_all(ctx)
    doc = yaml.safe_load(compose(tmp_path))
    assert doc["services"]["web"]["ports"] == ["9100:8080"]
    ctx = make(tmp_path / "n", [csvc("web")])
    run_all(ctx)
    assert "ports" not in yaml.safe_load(compose(tmp_path / "n"))["services"]["web"]


def test_apply_enables_podman_units_then_second_apply_is_silent(tmp_path):
    """I3: socket and boot restart are set up, idempotently, and are not writers."""
    state = {}

    class Stateful(RecordingRunner):
        def run(self, argv, **kw):
            if argv[:3] == ["systemctl", "--user", "enable"]:
                self.calls.append(list(argv))
                for u in argv[3:]:
                    if not u.startswith("--"):
                        state[u] = True
                return CP()
            if argv[:3] == ["systemctl", "--user", "is-enabled"]:
                self.calls.append(list(argv))
                return CP("enabled\n") if state.get(argv[3]) else CP("disabled\n", 1)
            if argv[:3] == ["systemctl", "--user", "is-active"]:
                self.calls.append(list(argv))
                return CP("active\n") if state.get(argv[3]) else CP("inactive\n", 3)
            return super().run(argv, **kw)

    ctx = make(tmp_path, runner=Stateful())
    rows = run_all(ctx)
    assert rows["podman.socket"].state == "installed"
    assert rows["podman-restart.service"].state == "installed"
    sysenable = [c[2:] for c in ctx.runner.calls if c[:3] == ["systemctl", "--user", "enable"]]
    assert sysenable == [["enable", "--now", "podman.socket"], ["enable", "podman-restart.service"]]
    ctx.runner.calls.clear()
    rows = run_all(ctx)
    assert rows["podman.socket"].state == "unchanged"
    assert ctx.runner.mutating_calls() == []


def test_plan_podman_units_would_enable_and_changes_nothing(tmp_path):
    ctx = make(tmp_path, runner=RecordingRunner())
    rows = run_all(ctx, apply=False)
    assert rows["podman.socket"].state == "would change: enable --now podman.socket"
    assert rows["podman-restart.service"].state == "would change: enable podman-restart.service"
    assert ctx.runner.mutating_calls() == []


def test_missing_podman_unit_fails_and_skips_containers(tmp_path):
    ctx = make(tmp_path, runner=RecordingRunner(responses={
        ("systemctl", "--user", "cat", "podman.socket"): CP("", 1)}))
    rows = run_all(ctx)
    assert rows["podman.socket"].state == "failed (podman.socket not found)"
    assert rows["container web"].state == "skipped (podman.socket not found)"
    assert rows["nginx alice"].state == "skipped (podman.socket not found)"
    assert rows["containers up"].state == "skipped (podman.socket not found)"
    assert not [c for c in ctx.runner.calls if c[:2] == ["podman", "build"]]
    assert not [c for c in ctx.runner.mutating_calls() if "up" in c]


def test_check_podman_rows(tmp_path):
    ctx = make(tmp_path)
    assert [r.state for r in containers.check_podman(ctx)] == ["running", "installed"]
    ctx = make(tmp_path / "x", runner=RecordingRunner())
    assert all(r.state.startswith("failed") for r in containers.check_podman(ctx))


def test_compose_renders_user_for_secret_readability(tmp_path):
    """I4: `user` lets a mode-600 secret be read by a non-root image."""
    ctx = make(tmp_path, [_bind(None, user="0:0")])
    run_all(ctx)
    doc = yaml.safe_load(compose(tmp_path))
    assert doc["services"]["web"]["user"] == "0:0"
    assert "user" not in doc["services"]["nginx-alice"]
    ctx = make(tmp_path / "n", [csvc("web")])
    run_all(ctx)
    assert "user" not in yaml.safe_load(compose(tmp_path / "n"))["services"]["web"]


def test_dollar_in_compose_values_is_escaped(tmp_path):
    """M3: docker-compose interpolates `$`; a literal one must be doubled."""
    ctx = make(tmp_path, [_bind(None, env={"PW": "pa$word"})])
    run_all(ctx)
    text = compose(tmp_path)
    assert "pa$$word" in text and "pa$word" not in text.replace("pa$$word", "")


def _context_repo(tmp_path, monkeypatch_dockerfile="Dockerfile"):
    ctx = make(tmp_path, [_bind(None, context="sub", dockerfile=monkeypatch_dockerfile)])
    repo = ctx.cfg.repos[0].path
    (repo / "sub").mkdir()
    (repo / "sub" / "Dockerfile").write_text("FROM scratch\nCOPY x /x\n")
    (repo / "sub" / "x").write_text("x")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "sub")
    return ctx


def test_build_context_is_subdirectory_of_the_archive(tmp_path):
    """K1: Dockerfile COPYs are relative to the subdirectory, not the repo root."""
    ctx = _context_repo(tmp_path)
    seen = {}

    class Spy(RecordingRunner):
        def run(self, argv, **kw):
            if argv[:2] == ["podman", "build"]:
                ctxdir = Path(argv[-1])
                seen["ctx"] = ctxdir.name
                seen["files"] = sorted(p.name for p in ctxdir.iterdir())
                seen["dockerfile"] = Path(argv[argv.index("-f") + 1])
            return super().run(argv, **kw)

    ctx.runner = Spy(responses=PODMAN_OK)
    rows = run_all(ctx)
    assert rows["container web"].state == "installed"
    assert seen["ctx"] == "sub" and seen["files"] == ["Dockerfile", "x"]
    assert seen["dockerfile"].name == "Dockerfile" and seen["dockerfile"].parent.name == "sub"


def test_missing_build_context_fails(tmp_path):
    ctx = make(tmp_path, [_bind(None, context="nope")])
    rows = run_all(ctx)
    assert rows["container web"].state == "failed (build context nope not in repo)"


def test_changing_context_or_dockerfile_rebuilds_same_commit(tmp_path):
    ctx = _context_repo(tmp_path)
    assert run_all(ctx)["container web"].state == "installed"
    assert run_all(ctx)["container web"].state == "unchanged"
    repo = ctx.cfg.repos[0].path
    (repo / "sub" / "Other").write_text("FROM scratch\n")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "other")
    head = subprocess.run(["git", "-C", str(repo), "rev-parse", "main"], capture_output=True,
                          text=True).stdout.strip()
    # Pretend the image for the new commit was already built, so only the
    # build spec (dockerfile) differs from what the stamp recorded.
    stamp = containers.read_stamp(tmp_path)
    stamp["built"]["web"] = head
    containers.write_stamp(tmp_path, stamp)
    ctx.cfg = replace(ctx.cfg, services=[_bind(None, context="sub", dockerfile="Other")])
    assert run_all(ctx)["container web"].state == "installed"
    assert run_all(ctx)["container web"].state == "unchanged"


# ---- deck trial: named volumes and missing bind sources ---------------------

def test_named_volume_is_declared_at_top_level(tmp_path):
    """Compose rejects a service that uses a named volume nobody declared."""
    ctx = make(tmp_path, [csvc("web", volumes=["~/data:/data", "models:/models"])])
    rows = run_all(ctx)
    doc = yaml.safe_load(compose(tmp_path))
    assert doc["volumes"] == {"models": {}}
    assert "models:/models" in doc["services"]["web"]["volumes"]
    assert rows["containers up"].state.startswith(("installed", "running", "unchanged"))


def test_no_volumes_section_without_named_volumes(tmp_path):
    ctx = make(tmp_path)
    run_all(ctx)
    assert "volumes" not in yaml.safe_load(compose(tmp_path))


def test_invalid_named_volume_fails_the_compose_row(tmp_path):
    ctx = make(tmp_path, [csvc("web", volumes=["bad name:/m"])])
    rows = run_all(ctx)
    assert rows["compose"].state.startswith("failed (invalid volume name")


def test_missing_bind_source_under_home_is_created_owner_only(tmp_path):
    """Rootless Podman refuses a bind mount whose source folder is missing."""
    ctx = make(tmp_path, [csvc("web", volumes=["~/new/data:/data"])])
    plan_rows = run_all(ctx, apply=False)
    assert plan_rows["compose"].state == f"would change: create {tmp_path / 'new/data'}"
    assert not (tmp_path / "new").exists()           # plan changes nothing
    run_all(ctx)
    d = tmp_path / "new/data"
    assert d.is_dir() and (d.stat().st_mode & 0o777) == 0o700


def test_missing_bind_source_outside_home_fails_not_created(tmp_path):
    outside = tmp_path.parent / f"{tmp_path.name}-outside" / "data"
    ctx = make(tmp_path, [csvc("web", volumes=[f"{outside}:/data"])])
    rows = run_all(ctx)
    assert rows["compose"].state == f"failed (bind mount source missing: {outside})"
    assert not outside.exists()


# --- podman-restart waits for the network at boot -------------------------
# In a user systemd instance network-online.target does not wait for the system
# network, so podman-restart can start containers before Wi-Fi has an address.
# Rootless Podman then never forms host.containers.internal, and every container
# that calls a host service (the cockpit -> Marlin) times out until restarted.
# Witnessed on the deck 2026-12-05: containers at 9.3 s, wlan0 up at 16.9 s.

WAIT_DROPIN = ".config/systemd/user/podman-restart.service.d/lmf-wait-for-network.conf"


def test_apply_installs_network_wait_dropin_and_reloads_once(tmp_path):
    ctx = make(tmp_path)
    rows = run_all(ctx)
    assert rows["podman-restart network wait"].state == "installed"
    text = (tmp_path / WAIT_DROPIN).read_text()
    assert "[Service]" in text
    assert "ExecStartPre=" in text and "route show default" in text
    reloads = [c for c in ctx.runner.calls if c[:3] == ["systemctl", "--user", "daemon-reload"]]
    assert len(reloads) == 1


def test_network_wait_second_apply_changes_nothing(tmp_path):
    ctx = make(tmp_path)
    run_all(ctx)
    ctx.runner.calls.clear()
    rows = run_all(ctx)
    assert rows["podman-restart network wait"].state == "unchanged"
    assert not [c for c in ctx.runner.calls if c[:3] == ["systemctl", "--user", "daemon-reload"]]


def test_plan_network_wait_writes_nothing(tmp_path):
    ctx = make(tmp_path)
    rows = run_all(ctx, apply=False)
    assert rows["podman-restart network wait"].state == "would change: write lmf-wait-for-network.conf"
    assert not (tmp_path / WAIT_DROPIN).exists()
    assert ctx.runner.mutating_calls() == []


def test_network_wait_skipped_when_podman_unit_missing(tmp_path):
    ctx = make(tmp_path, runner=RecordingRunner(responses={
        **PODMAN_OK,
        ("systemctl", "--user", "is-enabled", "podman-restart.service"): CP("", 1),
        ("systemctl", "--user", "cat", "podman-restart.service"): CP("", 1)}))
    rows = run_all(ctx)
    assert rows["podman-restart network wait"].state == "skipped (podman-restart.service not found)"
    assert not (tmp_path / WAIT_DROPIN).exists()


def test_network_wait_reload_failure_is_reported(tmp_path):
    ctx = make(tmp_path, runner=RecordingRunner(responses={
        **PODMAN_OK, ("systemctl", "--user", "daemon-reload"): CP("", 1)}))
    rows = run_all(ctx)
    assert rows["podman-restart network wait"].state == "failed (daemon-reload rc 1)"


# --- bind addresses and the address wait ------------------------------------

def _with_bind(svc, binds, port):
    import dataclasses
    return dataclasses.replace(svc, bind=binds, port=port)


def test_container_publishes_per_address(tmp_path):
    s = _with_bind(csvc("api"), ("127.0.0.1", "198.51.100.1"), 9100)
    ctx = make(tmp_path, [csvc("web"), s])
    run_all(ctx)
    text = compose(tmp_path)
    assert '"127.0.0.1:9100:8080"' in text and '"198.51.100.1:9100:8080"' in text


def test_default_bind_keeps_bare_publish_line(tmp_path):
    import dataclasses
    ctx = make(tmp_path, [csvc("web"), dataclasses.replace(csvc("api"), port=9100)])
    run_all(ctx)
    assert '"9100:8080"' in compose(tmp_path)


def test_ipv6_bind_is_bracketed(tmp_path):
    ctx = make(tmp_path, [csvc("web"), _with_bind(csvc("api"), ("::1",), 9100)])
    run_all(ctx)
    assert '"[::1]:9100:8080"' in compose(tmp_path)


def test_operator_tls_port_publishes_per_address(tmp_path):
    import dataclasses
    ctx = make(tmp_path)
    ctx.cfg.operators[0] = dataclasses.replace(ctx.cfg.operators[0], bind=("127.0.0.1", "198.51.100.1"))
    run_all(ctx)
    text = compose(tmp_path)
    assert '"127.0.0.1:9443:8443"' in text and '"198.51.100.1:9443:8443"' in text


def test_wait_dropin_includes_address(tmp_path):
    import dataclasses
    ctx = make(tmp_path)
    ctx.cfg = dataclasses.replace(
        ctx.cfg, instance=dataclasses.replace(ctx.cfg.instance, wait_for_address="198.51.100.1"))
    run_all(ctx)
    text = (tmp_path / WAIT_DROPIN).read_text()
    assert "inet 198.51.100.1/" in text and "route show default" in text
    assert text.count("ExecStartPre=") == 2 and "TimeoutStartSec=300" in text


def test_wait_dropin_unchanged_without_address(tmp_path):
    ctx = make(tmp_path)
    run_all(ctx)
    expected = (containers.TEMPLATES / "systemd" / "podman-restart-wait.conf").read_text()
    assert (tmp_path / WAIT_DROPIN).read_text() == expected
