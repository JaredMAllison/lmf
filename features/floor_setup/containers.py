"""Container services and the nginx TLS front, rootless via Podman.

Images are built only from a committed ref: the branch is exported with
`git archive` into a scratch directory, so uncommitted edits never reach an
image. A dirty build repo is skipped, not built. Writer-class containers are
refused outright (apply never starts a writer). Each operator gets one nginx
front (TLS + basic auth) with the htpasswd file and certs mounted read-only,
so no secret ever appears in a command argument, environment line or report.

Step order: build each image, write compose.yml, write each nginx conf, then
one `up -d` naming the included services explicitly. A stamp of built commits
and the last `up` digest makes a second identical apply issue no build or up.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tarfile
import tempfile
from pathlib import Path
from string import Template

from features.floor_setup import preflight
from features.floor_setup.config import (
    SPELLBOOK_BASE_PATH, Config, Operator, Service, spellbook_socket_dir)
from features.floor_setup.core import Ctx, Result
from features.floor_setup.state import read_stamp, write_stamp
from features.floor_setup.tls import server_cert_paths

TEMPLATES = Path(__file__).parent / "templates"
NGINX_IMAGE = "docker.io/library/nginx:1.27-alpine"
HOST_ALIAS = "host.containers.internal:host-gateway"
_SAFE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
WRITER_MSG = "failed (writer containers not supported; use kind unit or timer)"


def project(cfg: Config) -> str:
    return f"lmf-{cfg.instance.name}"


def compose_path(ctx: Ctx) -> Path:
    return ctx.home / ".config" / "lmf" / "compose" / "compose.yml"


def nginx_conf_path(ctx: Ctx, op: Operator) -> Path:
    return ctx.home / ".config" / "lmf" / "nginx" / f"{op.name}.conf"


def nginx_main_path(ctx: Ctx) -> Path:
    return ctx.home / ".config" / "lmf" / "nginx" / "nginx.conf"


def _q(value: str) -> str:
    """YAML double-quoted scalar (JSON strings are valid YAML).

    `$` is doubled: docker-compose interpolates `$VAR` in values, and a
    literal dollar must reach the container unchanged.
    """
    if any(ord(c) < 32 or ord(c) == 127 for c in value):
        raise ValueError("invalid character in value")
    return json.dumps(value).replace("$", "$$")


def _expand(ctx: Ctx, vol: str) -> str:
    return str(ctx.home / vol[2:]) if vol.startswith("~/") else vol


def _volume_source(vol: str) -> str:
    return vol.split(":", 1)[0]


def _is_named(vol: str) -> bool:
    """A source that is not a path is a compose named volume (e.g. "models:/models")."""
    src = _volume_source(vol)
    return not src.startswith(("/", ".", "~"))


def _named_volumes(ctx: Ctx, sh: "_Shared") -> list[str]:
    names = set()
    for s in _container_services(ctx.cfg):
        if s.cls != "standby" or s.name in sh.out or s.name not in sh.refs:
            continue
        for v in s.container.volumes:
            if _is_named(v):
                src = _volume_source(v)
                if not _SAFE_NAME.match(src):
                    raise ValueError(f"invalid volume name {src}")
                names.add(src)
    return sorted(names)


def _missing_bind_sources(ctx: Ctx, sh: "_Shared") -> list[Path]:
    """Host folders a running container would bind-mount but that do not exist yet.

    Rootless Podman refuses a bind mount whose source is missing (Docker creates it)."""
    missing = []
    for s in _container_services(ctx.cfg):
        if s.cls != "standby" or s.name in sh.out or s.name not in sh.refs:
            continue
        for v in s.container.volumes:
            if not _is_named(v):
                p = Path(_volume_source(_expand(ctx, v)))
                if not p.exists() and p not in missing:
                    missing.append(p)
    return missing


def _mount(path: Path, dest: str) -> str:
    p = str(path)
    if ":" in p:
        raise ValueError("invalid character in mount path")
    return f"{p}:{dest}:ro"


def compose_cmd(ctx: Ctx) -> list[str]:
    """docker-compose when it runs, else `podman compose` (what preflight accepts)."""
    r = ctx.runner.run(["docker-compose", "--version"])
    return ["docker-compose"] if r.returncode == 0 else ["podman", "compose"]


def env(ctx: Ctx) -> dict:
    runtime = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    return {**os.environ, "DOCKER_HOST": f"unix://{runtime}/podman/podman.sock"}


PODMAN_SOCKET = "podman.socket"
PODMAN_RESTART = "podman-restart.service"


def check_podman(ctx: Ctx) -> list[Result]:
    """Read-only: the socket compose talks to, and the boot-time container restart."""
    from features.floor_setup.units import _is_active, _is_enabled  # lazy: units imports preflight
    sock = (Result(PODMAN_SOCKET, "running") if _is_active(ctx, PODMAN_SOCKET)
            else Result(PODMAN_SOCKET, f"failed ({PODMAN_SOCKET} not active)"))
    boot = (Result(PODMAN_RESTART, "installed") if _is_enabled(ctx, PODMAN_RESTART)
            else Result(PODMAN_RESTART, f"failed ({PODMAN_RESTART} not enabled)"))
    return [sock, boot]


class PodmanUnitStep:
    """Ensure a rootless Podman user unit is enabled (and for the socket, active).

    Neither unit is a writer. Probes first, so a second apply makes no
    mutating call; a missing unit is a failure that skips the containers.
    """

    def __init__(self, unit: str, now: bool, sh: "_Shared"):
        self.unit, self.now, self.sh = unit, now, sh
        self.piece = unit

    def _go(self, ctx: Ctx, apply: bool) -> Result:
        from features.floor_setup.units import _is_active, _is_enabled, _systemctl
        ok = _is_enabled(ctx, self.unit) and (not self.now or _is_active(ctx, self.unit))
        if ok:
            return Result(self.piece, "unchanged")
        if _systemctl(ctx, "cat", self.unit).returncode != 0:
            self.sh.podman_failed = f"{self.unit} not found"
            return Result(self.piece, f"failed ({self.unit} not found)")
        argv = ["enable", "--now", self.unit] if self.now else ["enable", self.unit]
        if not apply:
            return Result(self.piece, "would change: " + " ".join(argv))
        r = _systemctl(ctx, *argv)
        if r.returncode != 0:
            self.sh.podman_failed = f"{self.unit} could not be enabled"
            return Result(self.piece, f"failed (systemctl {argv[0]} rc {r.returncode})")
        return Result(self.piece, "installed")

    def plan(self, ctx: Ctx) -> Result:
        return self._go(ctx, False)

    def apply(self, ctx: Ctx) -> Result:
        return self._go(ctx, True)


WAIT_DROPIN = "lmf-wait-for-network.conf"


def wait_dropin_path(ctx: Ctx) -> Path:
    return ctx.home / ".config" / "systemd" / "user" / f"{PODMAN_RESTART}.d" / WAIT_DROPIN


# Optional second wait: a tunnel address that appears after the default route.
ADDRESS_WAIT = (
    "ExecStartPre=/bin/sh -c \"for i in $(seq 90); do ip -4 addr show | grep -qF 'inet {addr}/' "
    "&& exit 0; sleep 1; done; echo 'podman-restart: {addr} absent after 90 s, starting anyway' >&2\"\n")


class NetworkWaitStep:
    """Make podman-restart wait for a default route before starting containers.

    A user systemd instance's network-online.target does not wait for the
    system network, so at boot the containers can start before the host has
    an address; rootless Podman then never maps host.containers.internal and
    every host call from a container times out (deck, 2026-12-05). The drop-in
    is written only when it differs, followed by this step's own daemon-reload.
    """
    piece = "podman-restart network wait"

    def __init__(self, sh: "_Shared"):
        self.sh = sh

    def _go(self, ctx: Ctx, apply: bool) -> Result:
        from features.floor_setup.units import _systemctl
        if self.sh.podman_failed:
            return Result(self.piece, f"skipped ({self.sh.podman_failed})")
        text = (TEMPLATES / "systemd" / "podman-restart-wait.conf").read_text()
        addr = ctx.cfg.instance.wait_for_address
        if addr is not None:
            text = text.replace("TimeoutStartSec=", ADDRESS_WAIT.format(addr=addr) + "TimeoutStartSec=", 1)
        r = _write(wait_dropin_path(ctx), text, self.piece, apply)
        if r.state != "installed":
            return r
        rr = _systemctl(ctx, "daemon-reload")
        if rr.returncode != 0:
            return Result(self.piece, f"failed (daemon-reload rc {rr.returncode})")
        return r

    def plan(self, ctx: Ctx) -> Result:
        return self._go(ctx, False)

    def apply(self, ctx: Ctx) -> Result:
        return self._go(ctx, True)


def _image(cfg: Config, s: Service, commit: str) -> str:
    return f"localhost/{project(cfg)}-{s.name}:{commit[:12]}"


def _container_services(cfg: Config) -> list[Service]:
    return [s for s in cfg.services if s.kind == "container"]


class _Shared:
    def __init__(self):
        self.refs: dict[str, str] = {}      # service -> commit its image is (or will be) built from
        self.out: set[str] = set()          # services left out of compose/up (blocked, failed, skipped)
        self.compose_text: str = ""
        self.up_names: list[str] = []
        self.up_digest: str = ""
        self.changed_built = False
        self.blocked: set[str] = set()      # services blocked before containers ran
        self.tls_failed = False
        self.fronts: dict[str, str] = {}    # nginx service -> digest of conf + main conf + cert/key
        self.podman_failed: str | None = None  # why the podman units are unusable
        self.rebuilt: set[str] = set()      # services whose image is (or would be) rebuilt this run
        self.front_upstream: dict[str, str] = {}  # nginx service -> its operator's upstream


def _front_skip(ctx: Ctx, sh: _Shared, op: Operator) -> str | None:
    if sh.podman_failed:
        return f"skipped ({sh.podman_failed})"
    if sh.tls_failed:
        return "skipped (tls failed)"
    up = next((s for s in ctx.cfg.services if s.name == op.upstream), None)
    if up is None:
        return f"skipped (unknown upstream {op.upstream})"
    if up.name in sh.blocked:
        return f"skipped (upstream {op.upstream} blocked)"
    if up.kind == "container":
        if up.name in sh.out or up.name not in sh.refs:
            return f"skipped (upstream {op.upstream} unavailable)"
    elif up.port is None:
        return f"skipped (upstream {op.upstream} has no port)"
    problem = preflight.secret_problem(ctx.cfg, op.htpasswd_secret)
    if problem:
        return f"skipped ({problem})"
    return None


def _render_nginx(ctx: Ctx, op: Operator) -> str:
    cfg = ctx.cfg
    up = next(s for s in cfg.services if s.name == op.upstream)
    if not _SAFE_NAME.match(op.upstream):
        raise ValueError("invalid upstream name")
    if up.kind == "container":
        host, port = up.name, up.container.internal_port
    else:
        host, port = "host.containers.internal", up.port
    return Template((TEMPLATES / "nginx" / "operator.conf.tmpl").read_text()).substitute(
        operator=op.name, server_name=cfg.instance.host_name,
        upstream=host, port=port, spellbook=_spellbook_location(op))


SPELLBOOK_MOUNT = "/run/spellbook"


def _spellbook_location(op: Operator) -> str:
    """The /spellbook/ proxy to the operator's ttyd socket, or nothing.

    Under this front's TLS + basic auth; WebSocket upgrade for the terminal; long
    timeouts so an idle shell is not cut. Empty without a spellbook, so a front
    without one renders exactly as before.
    """
    if op.spellbook is None:
        return ""
    if not _SAFE_NAME.match(op.name):
        raise ValueError("invalid operator name")
    return (
        "    # Spellbook: ttyd on a UNIX socket (no TCP port), only reachable through this front.\n"
        f"    location {SPELLBOOK_BASE_PATH}/ {{\n"
        f"        proxy_pass http://unix:{SPELLBOOK_MOUNT}/{op.name}.sock;\n"
        "        proxy_http_version 1.1;\n"
        "        proxy_set_header Upgrade $http_upgrade;\n"
        '        proxy_set_header Connection "upgrade";\n'
        "        proxy_set_header Host $host;\n"
        "        proxy_read_timeout 1d;\n"
        "        proxy_send_timeout 1d;\n"
        + _spellbook_css(op.spellbook.css)
        + "    }\n\n")


def _spellbook_css(css: str | None) -> str:
    """Inject the operator's CSS into ttyd's page (xterm's theme cannot style the native
    scrollbar). sub_filter needs an uncompressed upstream response, hence Accept-Encoding."""
    if not css:
        return ""
    if any(c in "'\\$<>" or ord(c) < 32 for c in css):
        raise ValueError("invalid character in spellbook css")
    return ('        proxy_set_header Accept-Encoding "";\n'
            "        sub_filter_types text/html;\n"
            f"        sub_filter '</head>' '<style>{css}</style></head>';\n"
            "        sub_filter_once on;\n")


DEFAULT_BIND = ("0.0.0.0",)


def _publish(binds: tuple[str, ...], host_port: int, target: int) -> list[str]:
    """One publish line per bind address; IPv6 literals are bracketed.

    The default (any IPv4) keeps the bare "host:target" form, so existing
    compose files do not change.
    """
    if binds == DEFAULT_BIND:
        return [f"{host_port}:{target}"]
    return [f"{'[' + a + ']' if ':' in a else a}:{host_port}:{target}" for a in binds]


def _service_block(name: str, image: str, volumes: list[str], ports: list[str],
                   env_files: list[str] = (), env: dict[str, str] | None = None,
                   user: str | None = None) -> str:
    lines = [f"  {name}:", f"    image: {_q(image)}", "    restart: unless-stopped",
             "    extra_hosts:", f"      - {_q(HOST_ALIAS)}"]
    if user:
        lines.append(f"    user: {_q(user)}")
    if env_files:
        lines += ["    env_file:"] + [f"      - {_q(f)}" for f in env_files]
    if env:
        lines += ["    environment:"] + [f"      {_q(k)}: {_q(v)}" for k, v in sorted(env.items())]
    if ports:
        lines += ["    ports:"] + [f"      - {_q(p)}" for p in ports]
    if volumes:
        lines += ["    volumes:"] + [f"      - {_q(v)}" for v in volumes]
    return "\n".join(lines)


def _render_compose(ctx: Ctx, sh: _Shared) -> tuple[str, list[str]]:
    cfg = ctx.cfg
    blocks, names = [], []
    for s in _container_services(cfg):
        if s.cls != "standby" or s.name in sh.out or s.name not in sh.refs:
            continue
        vols = [_expand(ctx, v) for v in s.container.volumes]
        for name in s.secrets:
            if not _SAFE_NAME.match(name):
                raise ValueError(f"invalid secret name {name}")
            vols.append(_mount(cfg.secrets[name].path, f"/run/secrets/{name}"))
        env_files = []
        if s.env_file_secret:
            p = str(cfg.secrets[s.env_file_secret].path)
            _q(p)
            env_files.append(p)
        ports = (_publish(s.bind, s.port, s.container.internal_port)
                 if s.port is not None else [])
        blocks.append(_service_block(s.name, _image(cfg, s, sh.refs[s.name]), vols, ports,
                                     env_files, s.env, s.container.user))
        names.append(s.name)
    crt, key = server_cert_paths(ctx)
    for op in cfg.operators:
        if _front_skip(ctx, sh, op):
            continue
        vols = [_mount(nginx_main_path(ctx), "/etc/nginx/nginx.conf"),
                _mount(nginx_conf_path(ctx, op), "/etc/nginx/conf.d/default.conf"),
                _mount(cfg.secrets[op.htpasswd_secret].path, "/etc/nginx/htpasswd"),
                _mount(crt, "/etc/nginx/tls/server.crt"),
                _mount(key, "/etc/nginx/tls/server.key")]
        if op.spellbook is not None:
            vols.append(_mount(spellbook_socket_dir(ctx.home), SPELLBOOK_MOUNT))
        n = f"nginx-{op.name}"
        blocks.append(_service_block(n, NGINX_IMAGE, vols, _publish(op.bind, op.tls_port, 8443)))
        names.append(n)
    text = Template((TEMPLATES / "compose" / "compose.yml.tmpl").read_text()).substitute(
        project=_q(project(cfg)), services="\n".join(blocks) if blocks else "  {}")
    if not blocks:
        text = text.replace("services:\n  {}", "services: {}")
    named = _named_volumes(ctx, sh)
    if named:
        text = text.rstrip("\n") + "\nvolumes:\n" + "".join(f"  {n}: {{}}\n" for n in named)
    return text, names


def _spec_digest(s: Service) -> str:
    """What besides the commit shapes the image: changing it must rebuild."""
    c = s.container
    return hashlib.sha256(f"{c.context or ''}\0{c.dockerfile}".encode()).hexdigest()


def _git(ctx: Ctx, repo: Path, *args: str):
    return ctx.runner.run(["git", "-C", str(repo), *args])


class BuildStep:
    def __init__(self, s: Service, blocked: set[str], sh: _Shared):
        self.s, self.blocked, self.sh = s, blocked, sh
        self.piece = f"container {s.name}"

    def _go(self, ctx: Ctx, apply: bool) -> Result:
        s, sh = self.s, self.sh
        if s.cls == "writer":
            sh.out.add(s.name)
            return Result(self.piece, WRITER_MSG)
        if s.name in self.blocked:
            sh.out.add(s.name)
            return Result(self.piece, "skipped (blocked by preflight)")
        if sh.podman_failed:
            sh.out.add(s.name)
            return Result(self.piece, f"skipped ({sh.podman_failed})")
        repo = next((r for r in ctx.cfg.repos if r.name == s.container.build_repo), None)
        if repo is None or not repo.path.is_dir():
            sh.out.add(s.name)
            return Result(self.piece, f"failed (build repo {s.container.build_repo} not cloned)")
        head = _git(ctx, repo.path, "rev-parse", "--verify", f"refs/heads/{repo.branch}^{{commit}}")
        if head.returncode != 0:
            sh.out.add(s.name)
            return Result(self.piece, f"failed (branch {repo.branch} not found)")
        commit = head.stdout.strip()
        stamp = read_stamp(ctx.home)
        spec = _spec_digest(s)
        if stamp["built"].get(s.name) == commit and stamp["spec"].get(s.name) == spec:
            sh.refs[s.name] = commit
            return Result(self.piece, "unchanged")
        if _git(ctx, repo.path, "status", "--porcelain", "--untracked-files=no").stdout.strip():
            # A previously built image can still be run; otherwise leave it out.
            old = stamp["built"].get(s.name)
            if old:
                sh.refs[s.name] = old
            else:
                sh.out.add(s.name)
            return Result(self.piece, "skipped (dirty tree)")
        sh.refs[s.name] = commit
        sh.changed_built = True
        sh.rebuilt.add(s.name)
        if not apply:
            return Result(self.piece, f"would change: build from {repo.branch} at {commit[:12]}")
        r = self._build(ctx, repo, commit)
        if r is not None:
            sh.refs.pop(s.name, None)
            sh.out.add(s.name)
            return r
        stamp["built"][s.name] = commit
        stamp["spec"][s.name] = spec
        write_stamp(ctx.home, stamp)
        return Result(self.piece, "installed", f"built from {repo.branch} at {commit[:12]}")

    def _build(self, ctx: Ctx, repo, commit: str) -> Result | None:
        s = self.s
        scratch = Path(tempfile.mkdtemp(prefix="lmf-build-"))
        try:
            tar = scratch / "context.tar"
            ctxdir = scratch / "context"
            a = _git(ctx, repo.path, "archive", "--format=tar", "-o", str(tar), commit)
            if a.returncode != 0:
                return Result(self.piece, f"failed (git archive: {a.stderr.strip()[:200]})")
            ctxdir.mkdir()
            with tarfile.open(tar) as t:
                if hasattr(tarfile, "data_filter"):
                    t.extractall(ctxdir, filter="data")
                else:  # pragma: no cover - old interpreters
                    t.extractall(ctxdir)
            root = ctxdir.resolve()
            build_ctx = (root / s.container.context).resolve() if s.container.context else root
            if not build_ctx.is_relative_to(root) or not build_ctx.is_dir():
                return Result(self.piece, f"failed (build context {s.container.context} not in repo)")
            dockerfile = (build_ctx / s.container.dockerfile).resolve()
            if not dockerfile.is_relative_to(build_ctx) or not dockerfile.is_file():
                return Result(self.piece, f"failed (dockerfile {s.container.dockerfile} not in repo)")
            b = ctx.runner.run(["podman", "build", "-t", _image(ctx.cfg, s, commit),
                                "-f", str(dockerfile), str(build_ctx)], timeout=1800)
            if b.returncode != 0:
                tail = (b.stderr.strip().splitlines() or [f"rc {b.returncode}"])[-1][:200]
                return Result(self.piece, f"failed (build: {tail})")
            return None
        finally:
            shutil.rmtree(scratch, ignore_errors=True)

    def plan(self, ctx: Ctx) -> Result:
        return self._go(ctx, False)

    def apply(self, ctx: Ctx) -> Result:
        return self._go(ctx, True)


def _write(path: Path, text: str, piece: str, apply: bool) -> Result:
    if path.is_file() and path.read_text() == text:
        return Result(piece, "unchanged")
    if not apply:
        return Result(piece, f"would change: write {path.name}")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return Result(piece, "installed")


class ComposeStep:
    piece = "compose"

    def __init__(self, sh: _Shared):
        self.sh = sh

    def _go(self, ctx: Ctx, apply: bool) -> Result:
        try:
            text, names = _render_compose(ctx, self.sh)
        except ValueError as e:
            return Result(self.piece, f"failed ({e})")
        self.sh.compose_text, self.sh.up_names = text, names
        self.sh.up_digest = hashlib.sha256(
            (text + "\0" + " ".join(names)).encode()).hexdigest()
        missing = _missing_bind_sources(ctx, self.sh)
        outside = [p for p in missing if not p.is_relative_to(ctx.home)]
        if outside:
            return Result(self.piece, "failed (bind mount source missing: "
                          + ", ".join(map(str, outside)) + ")")
        if missing and not apply:
            return Result(self.piece, "would change: create " + ", ".join(map(str, missing)))
        for p in missing:   # only under home: an empty folder, owner-only
            p.mkdir(mode=0o700, parents=True)
        return _write(compose_path(ctx), text, self.piece, apply)

    def plan(self, ctx: Ctx) -> Result:
        return self._go(ctx, False)

    def apply(self, ctx: Ctx) -> Result:
        return self._go(ctx, True)


class NginxStep:
    def __init__(self, op: Operator, sh: _Shared):
        self.op, self.sh = op, sh
        self.piece = f"nginx {op.name}"

    def _go(self, ctx: Ctx, apply: bool) -> Result:
        skip = _front_skip(ctx, self.sh, self.op)
        if skip:
            return Result(self.piece, skip)
        try:
            text = _render_nginx(ctx, self.op)
        except ValueError as e:
            return Result(self.piece, f"failed ({e})")
        main = (TEMPLATES / "nginx" / "nginx.conf.tmpl").read_text()
        crt, key = server_cert_paths(ctx)
        h = hashlib.sha256()
        for part in (text.encode(), main.encode(),
                     crt.read_bytes() if crt.is_file() else b"",
                     key.read_bytes() if key.is_file() else b""):
            h.update(hashlib.sha256(part).digest())
        self.sh.fronts[f"nginx-{self.op.name}"] = h.hexdigest()
        self.sh.front_upstream[f"nginx-{self.op.name}"] = self.op.upstream
        a = _write(nginx_main_path(ctx), main, self.piece, apply)
        b = _write(nginx_conf_path(ctx, self.op), text, self.piece, apply)
        return b if b.state != "unchanged" else a

    def plan(self, ctx: Ctx) -> Result:
        return self._go(ctx, False)

    def apply(self, ctx: Ctx) -> Result:
        return self._go(ctx, True)


class UpStep:
    piece = "containers up"

    def __init__(self, sh: _Shared):
        self.sh = sh

    def _go(self, ctx: Ctx, apply: bool) -> Result:
        sh = self.sh
        if sh.podman_failed:
            return Result(self.piece, f"skipped ({sh.podman_failed})")
        if not sh.up_names or not sh.compose_text:
            return Result(self.piece, "unchanged")
        stamp = read_stamp(ctx.home)
        old = stamp.get("fronts", {})
        # Compose does not recreate a container when only a mounted file changed.
        # A rebuilt upstream comes back with a new address, and nginx resolved the old one at
        # start: without a restart the front answers 502 after login (seen 2026-12-09).
        recreate = [n for n, d in sorted(sh.fronts.items())
                    if n in sh.up_names and n in old
                    and (old[n] != d or sh.front_upstream.get(n) in sh.rebuilt)]
        need_up = stamp["up"] != sh.up_digest
        if not need_up and not recreate and all(old.get(n) == d for n, d in sh.fronts.items()):
            return Result(self.piece, "unchanged")
        if not apply:
            what = ["up -d " + " ".join(sh.up_names)] if need_up else []
            if recreate:
                what.append("force-recreate " + " ".join(recreate))
            return Result(self.piece, "would change: " + "; ".join(what or ["record front digests"]))
        base = [*compose_cmd(ctx), "-p", project(ctx.cfg), "-f", str(compose_path(ctx))]
        calls = ([["up", "-d", *sh.up_names]] if need_up else [])
        if recreate:
            calls.append(["up", "-d", "--force-recreate", *recreate])
        ran = False
        for c in calls:
            r = ctx.runner.run(base + c, env=env(ctx), timeout=600)
            if r.returncode != 0:
                tail = (r.stderr.strip().splitlines() or [f"rc {r.returncode}"])[-1][:200]
                return Result(self.piece, f"failed (up: {tail})")
            ran = True
        stamp["up"] = sh.up_digest
        stamp["fronts"] = {n: d for n, d in sh.fronts.items() if n in sh.up_names}
        write_stamp(ctx.home, stamp)
        return Result(self.piece, "running" if ran else "unchanged")

    def plan(self, ctx: Ctx) -> Result:
        return self._go(ctx, False)

    def apply(self, ctx: Ctx) -> Result:
        return self._go(ctx, True)


def container_steps(cfg: Config, blocked: set[str], tls_failed: bool = False) -> list:
    sh = _Shared()
    sh.blocked, sh.tls_failed = blocked, tls_failed
    return ([PodmanUnitStep(PODMAN_SOCKET, True, sh), PodmanUnitStep(PODMAN_RESTART, False, sh),
             NetworkWaitStep(sh)]
            + [BuildStep(s, blocked, sh) for s in _container_services(cfg)]
            + [ComposeStep(sh)]
            + [NginxStep(op, sh) for op in cfg.operators]
            + [UpStep(sh)])
