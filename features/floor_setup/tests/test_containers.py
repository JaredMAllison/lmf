"""Container step tests: git is real (tmp repos); podman/docker-compose go through RecordingRunner."""
import subprocess

import yaml

from features.floor_setup import containers
from features.floor_setup.config import (
    Commit, Config, ContainerSpec, Instance, Operator, Repo, Secret, Service)
from features.floor_setup.core import Ctx, RecordingRunner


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


def make(tmp_path, services=None, operators=None, dirty=False, htpasswd=True):
    repo = make_repo(tmp_path)
    if dirty:
        (repo / "Dockerfile").write_text("FROM scratch\n# edit\n")
    sec = tmp_path / "sec"
    sec.mkdir()
    if htpasswd:
        (sec / "htp").write_text("alice:$apr1$SECRETHASH\n")
    cfg = Config(
        instance=Instance("t", "h.example", "192.0.2.10"),
        repos=[Repo("app", "u", repo, "main", "ff-only", None)],
        operators=operators if operators is not None else [Operator("alice", 9443, "web", "htp")],
        services=services if services is not None else [csvc("web", volumes=["~/data:/data"])],
        secrets={"htp": Secret("htp", sec / "htp")},
        backup=None, commit=Commit(True, True))
    return Ctx(cfg, tmp_path, RecordingRunner(), dry=False)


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
    assert any(c[:3] == ["git", "-C", str(clean / "app")] and "archive" in c and "main" in c
               for c in ctx.runner.calls)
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
