"""Load and validate a floor-setup instance TOML into frozen dataclasses.

Pure parsing and validation: no I/O beyond reading the one config file.
Every error is a ConfigError whose message names the section and key.
"""
from __future__ import annotations

import ipaddress
import re
import shlex
import tomllib
from urllib.parse import urlsplit
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal


class ConfigError(Exception):
    """Raised for any invalid config; message names section and key."""


@dataclass(frozen=True)
class Instance:
    name: str
    host_name: str
    host_ip: str
    wait_for_address: str | None = None   # IPv4 podman-restart waits for at boot


@dataclass(frozen=True)
class Repo:
    name: str
    url: str
    path: Path
    branch: str
    follow: Literal["ff-only", "none"]
    token_secret: str | None


@dataclass(frozen=True)
class OperatorSpellbook:
    """The operator's Spellbook: a writable ttyd shell reached only through their TLS front."""
    workdir: Path
    command: str
    env: dict[str, str]
    client_options: dict[str, str] = field(default_factory=dict)   # ttyd -t key=value (xterm.js)
    css: str | None = None   # injected into ttyd's page by the front (e.g. the native scrollbar)


@dataclass(frozen=True)
class Operator:
    name: str
    tls_port: int
    upstream: str
    htpasswd_secret: str
    bind: tuple[str, ...] = ("0.0.0.0",)  # host addresses the TLS port is published on
    spellbook: OperatorSpellbook | None = None


@dataclass(frozen=True)
class ContainerSpec:
    build_repo: str
    dockerfile: str
    internal_port: int
    volumes: list[str]
    user: str | None = None      # compose `user:`; "0:0" is the host user under rootless Podman
    context: str | None = None   # build-context subdirectory of the exported repo


@dataclass(frozen=True)
class Service:
    name: str
    cls: Literal["writer", "standby"]
    kind: Literal["unit", "timer", "container"]
    repo: str | None
    workdir: str
    command: str
    schedule: str | None
    venv: bool
    env: dict[str, str]
    env_file_secret: str | None
    secrets: list[str]
    port: int | None
    container: ContainerSpec | None
    bind: tuple[str, ...] = ("0.0.0.0",)  # host addresses the service listens on
    bind_env: str | None = None           # unit only: env var that receives the bind list


@dataclass(frozen=True)
class Secret:
    name: str
    path: Path


@dataclass(frozen=True)
class Backup:
    target_host: str
    target_user: str
    target_path: str
    paths: list[Path]
    schedule: str
    password_secret: str
    restic_version: str
    restic_sha256: str
    # How restic reaches the target. "sftp" (default) is restic's own sftp backend.
    # "rclone" runs restic's rclone backend over the same ssh alias: needed for
    # targets whose sftp server restic cannot write to (Windows OpenSSH).
    transport: str = "sftp"
    rclone_version: str = ""
    rclone_sha256: str = ""


TRANSPORTS = ("sftp", "rclone")


@dataclass(frozen=True)
class Spellbook:
    ttyd_version: str
    ttyd_sha256: str


@dataclass(frozen=True)
class Commit:
    writes_committed: bool
    push_path_configured: bool


@dataclass(frozen=True)
class Config:
    instance: Instance
    repos: list[Repo]
    operators: list[Operator]
    services: list[Service]
    secrets: dict[str, Secret]
    backup: Backup | None
    commit: Commit
    spellbook: Spellbook | None = None


_MISSING = object()
_MIN_PORT = 1024


def _check_keys(section: str, table: dict, allowed: set[str]) -> None:
    unknown = sorted(set(table) - allowed)
    if unknown:
        raise ConfigError(f"[{section}] unknown key '{unknown[0]}' (allowed: {', '.join(sorted(allowed))})")


def _get(section: str, table: dict, key: str, typ: type, default: Any = _MISSING) -> Any:
    """Fetch table[key], enforcing its type (bool is not accepted as int)."""
    if key not in table:
        if default is _MISSING:
            raise ConfigError(f"[{section}] missing required key '{key}'")
        return default
    val = table[key]
    if not isinstance(val, typ) or (typ is int and isinstance(val, bool)):
        raise ConfigError(f"[{section}] key '{key}' must be {typ.__name__}, got {type(val).__name__}")
    return val


def _choice(section: str, table: dict, key: str, options: tuple[str, ...]) -> str:
    val = _get(section, table, key, str)
    if val not in options:
        raise ConfigError(f"[{section}] key '{key}' must be one of {', '.join(options)}, got '{val}'")
    return val


def _port(section: str, table: dict, key: str, default: Any = _MISSING) -> Any:
    val = _get(section, table, key, int, default)
    if val is not None and val < _MIN_PORT:
        raise ConfigError(f"[{section}] key '{key}' = {val} is privileged; ports must be >= {_MIN_PORT}")
    return val


def _str_list(section: str, table: dict, key: str, default: Any = _MISSING) -> list[str]:
    val = _get(section, table, key, list, default)
    for item in val:
        if not isinstance(item, str):
            raise ConfigError(f"[{section}] key '{key}' must be a list of strings")
    return list(val)


_NAME_RE = re.compile(r"^[A-Za-z0-9_.-]+$")


def _name(section: str, table: dict, key: str = "name") -> str:
    """A name that ends up in unit names and paths: no separators, no dots-only."""
    val = _get(section, table, key, str)
    if not _NAME_RE.fullmatch(val) or val in (".", ".."):
        raise ConfigError(f"[{section}] key '{key}' = {val!r} must match [A-Za-z0-9_.-]+ and not be '.' or '..'")
    return val


_LABEL_RE = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?")


def _hostname(section: str, table: dict, key: str) -> str:
    """A DNS hostname; it is interpolated into certs and nginx config."""
    val = _get(section, table, key, str)
    if len(val) > 253 or not all(_LABEL_RE.fullmatch(l) for l in val.split(".")):
        raise ConfigError(f"[{section}] key '{key}' = {val!r} is not a valid DNS hostname")
    return val


def _ip(section: str, table: dict, key: str) -> str:
    val = _get(section, table, key, str)
    try:
        if "%" in val:  # IPv6 scope ids are free text; they would reach certs/nginx unescaped
            raise ValueError("scope id")
        return str(ipaddress.ip_address(val))
    except ValueError:
        raise ConfigError(f"[{section}] key '{key}' = {val!r} is not a valid IP address") from None


def _bind(section: str, table: dict) -> tuple[str, ...]:
    """A non-empty, duplicate-free list of IP literals (no scope ids)."""
    if "bind" not in table:
        return ("0.0.0.0",)
    out: list[str] = []
    for item in _str_list(section, table, "bind"):
        try:
            if "%" in item:
                raise ValueError("scope id")
            addr = str(ipaddress.ip_address(item))
        except ValueError:
            raise ConfigError(
                f"[{section}] key 'bind' item {item!r} is not a valid IP address") from None
        if addr in out:
            raise ConfigError(f"[{section}] key 'bind' lists '{addr}' more than once")
        out.append(addr)
    if not out:
        raise ConfigError(f"[{section}] key 'bind' must list at least one address")
    return tuple(out)


_BIND_ENV_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def _wait_address(table: dict) -> str | None:
    if "wait_for_address" not in table:
        return None
    val = _ip("instance", table, "wait_for_address")
    if ipaddress.ip_address(val).version != 4:
        raise ConfigError("[instance] key 'wait_for_address' must be an IPv4 address")
    return val


def _path(raw: str, home: Path) -> Path:
    if raw == "~":
        return home
    if raw.startswith("~/"):
        return home / raw[2:]
    return Path(raw)


def _tables(raw: dict, key: str, required: bool = True) -> list[dict]:
    val = raw.get(key, _MISSING)
    if val is _MISSING:
        if required:
            raise ConfigError(f"missing required section [[{key}]]")
        return []
    if not isinstance(val, list) or not all(isinstance(t, dict) for t in val):
        raise ConfigError(f"[[{key}]] must be an array of tables")
    return val


def _single(raw: dict, key: str, required: bool) -> dict | None:
    val = raw.get(key)
    if val is None:
        if required:
            raise ConfigError(f"missing required section [{key}]")
        return None
    if not isinstance(val, dict):
        raise ConfigError(f"[{key}] must be a table")
    return val


def _parse_repo(t: dict, home: Path) -> Repo:
    _check_keys("repo", t, {"name", "url", "path", "branch", "follow", "token_secret"})
    url = _get("repo", t, "url", str)
    parts = urlsplit(url)
    if parts.scheme in ("http", "https") and (parts.username or parts.password or "@" in parts.netloc):
        raise ConfigError(
            "[repo] key 'url' must not embed credentials; use token_secret instead")
    raw_path = _get("repo", t, "path", str)
    if not (raw_path.startswith(("/", "~/")) or raw_path == "~"):
        raise ConfigError(
            f"[repo] key 'path' = {raw_path!r} must be absolute or start with '~/'")
    branch = _get("repo", t, "branch", str)
    if (not branch or branch.startswith("-")
            or any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in branch)):
        raise ConfigError(
            f"[repo] key 'branch' = {branch!r} must not be empty, start with '-', "
            "or contain whitespace or control characters")
    return Repo(
        name=_name("repo", t),
        url=url,
        path=_path(raw_path, home),
        branch=branch,
        follow=_choice("repo", t, "follow", ("ff-only", "none")),
        token_secret=_get("repo", t, "token_secret", str, None),
    )


def _env_table(section: str, t: dict) -> dict[str, str]:
    env = _get(section, t, "env", dict, {})
    for k, v in env.items():
        if not isinstance(v, str):
            raise ConfigError(f"[{section}] key 'env' value for '{k}' must be str")
    return dict(env)


def _parse_operator_spellbook(t: dict, home: Path) -> OperatorSpellbook:
    sec = "operator.spellbook"
    _check_keys(sec, t, {"workdir", "command", "env", "client_options", "css"})
    raw = _get(sec, t, "workdir", str)
    if not (raw.startswith(("/", "~/")) or raw == "~"):
        raise ConfigError(f"[{sec}] key 'workdir' = {raw!r} must be absolute or start with '~/'")
    command = _get(sec, t, "command", str, "/bin/bash -l")
    if not command.strip():
        raise ConfigError(f"[{sec}] key 'command' must not be empty")
    opts = _get(sec, t, "client_options", dict, {})
    for k, v in opts.items():
        if not _CLIENT_OPT_RE.fullmatch(k):
            raise ConfigError(f"[{sec}] key 'client_options' name {k!r} must match [A-Za-z][A-Za-z0-9]*")
        if not isinstance(v, str):
            raise ConfigError(f"[{sec}] key 'client_options' value for '{k}' must be str")
        if any(ord(c) < 32 or ord(c) == 127 for c in v):
            raise ConfigError(f"[{sec}] key 'client_options' value for '{k}' has a control character")
    css = _get(sec, t, "css", str, None)
    if css is not None:
        # It lands inside a single-quoted nginx sub_filter string, where $ expands variables.
        bad = sorted({c for c in css if c in "'\\$<>" or ord(c) < 32 or ord(c) == 127})
        if bad or not css.strip():
            raise ConfigError(f"[{sec}] key 'css' must be non-empty and must not contain "
                              "quotes, backslashes, '$', '<', '>' or control characters")
    return OperatorSpellbook(workdir=_path(raw, home), command=command, env=_env_table(sec, t),
                             client_options=dict(opts), css=css)


_CLIENT_OPT_RE = re.compile(r"[A-Za-z][A-Za-z0-9]*")


def _parse_operator(t: dict, home: Path) -> Operator:
    _check_keys("operator", t, {"name", "tls_port", "upstream", "htpasswd_secret", "bind", "spellbook"})
    sb = t.get("spellbook")
    if sb is not None and not isinstance(sb, dict):
        raise ConfigError("[operator] key 'spellbook' must be a table")
    return Operator(
        name=_name("operator", t),
        tls_port=_port("operator", t, "tls_port"),
        upstream=_get("operator", t, "upstream", str),
        htpasswd_secret=_get("operator", t, "htpasswd_secret", str),
        bind=_bind("operator", t),
        spellbook=_parse_operator_spellbook(sb, home) if sb is not None else None,
    )


_SHA256_RE = re.compile(r"[0-9a-fA-F]{64}")
_VERSION_RE = re.compile(r"[0-9]+(\.[0-9]+)*")


def _parse_spellbook(t: dict) -> Spellbook:
    _check_keys("spellbook", t, {"ttyd_version", "ttyd_sha256"})
    ver = _get("spellbook", t, "ttyd_version", str)
    if not _VERSION_RE.fullmatch(ver):
        raise ConfigError(f"[spellbook] key 'ttyd_version' = {ver!r} must be a dotted version like 1.7.7")
    sha = _get("spellbook", t, "ttyd_sha256", str)
    if not _SHA256_RE.fullmatch(sha):
        raise ConfigError("[spellbook] key 'ttyd_sha256' must be 64 hex characters")
    return Spellbook(ttyd_version=ver, ttyd_sha256=sha.lower())


SPELLBOOK_PREFIX = "spellbook-"
SPELLBOOK_BASE_PATH = "/spellbook"
_SUN_PATH_MAX = 107   # sockaddr_un.sun_path is 108 bytes including the NUL


def spellbook_socket_dir(home: Path) -> Path:
    return home / ".local" / "state" / "lmf" / "spellbook"


def spellbook_socket(home: Path, operator: str) -> Path:
    return spellbook_socket_dir(home) / f"{operator}.sock"


def ttyd_bin(home: Path) -> Path:
    return home / ".local" / "bin" / "ttyd"


def _spellbook_service(op: Operator, home: Path) -> Service:
    """The operator's ttyd as a standby unit: UNIX socket only, so no TCP port exists to reach it."""
    sb = op.spellbook
    sock = spellbook_socket(home, op.name)
    if len(str(sock).encode()) > _SUN_PATH_MAX:
        raise ConfigError(
            f"[operator] '{op.name}' spellbook socket path is longer than {_SUN_PATH_MAX} bytes: {sock}")
    try:
        cmd = shlex.split(sb.command)
    except ValueError as e:
        raise ConfigError(f"[operator.spellbook] key 'command' cannot be parsed: {e}") from None
    opts = {"titleFixed": "Spellbook", **sb.client_options}
    argv = [str(ttyd_bin(home)), "-W", "-i", str(sock), "-b", SPELLBOOK_BASE_PATH,
            "-w", str(sb.workdir)]
    for k, v in opts.items():
        argv += ["-t", f"{k}={v}"]
    argv += cmd
    return Service(
        name=SPELLBOOK_PREFIX + op.name, cls="standby", kind="unit", repo=None, workdir=".",
        command=shlex.join(argv), schedule=None, venv=False, env=dict(sb.env),
        env_file_secret=None, secrets=[], port=None, container=None)


def _parse_container(t: dict) -> ContainerSpec:
    _check_keys("service.container", t,
                {"build_repo", "dockerfile", "internal_port", "volumes", "user", "context"})
    user = _get("service.container", t, "user", str, None)
    if user is not None and not (re.fullmatch(r"\d+(:\d+)?", user) or _NAME_RE.fullmatch(user)):
        raise ConfigError(
            f"[service.container] key 'user' = {user!r} must be uid[:gid] digits or a name "
            "matching [A-Za-z0-9_.-]+")
    context = _get("service.container", t, "context", str, None)
    if context is not None:
        parts = Path(context).parts
        if (not context or context.startswith("/") or ".." in parts
                or any(ord(c) < 32 or ord(c) == 127 for c in context)):
            raise ConfigError(
                "[service.container] key 'context' must be a relative subdirectory without '..'")
    return ContainerSpec(
        build_repo=_get("service.container", t, "build_repo", str),
        dockerfile=_get("service.container", t, "dockerfile", str),
        internal_port=_port("service.container", t, "internal_port"),
        volumes=_str_list("service.container", t, "volumes", []),
        user=user,
        context=context,
    )


_SERVICE_KEYS = {
    "name", "class", "kind", "repo", "workdir", "command", "schedule", "venv",
    "env", "env_file_secret", "secrets", "port", "container", "bind", "bind_env",
}


def _parse_service(t: dict) -> Service:
    """Parse one [[service]]; any error names the entry once its name is known."""
    try:
        return _parse_service_entry(t)
    except ConfigError as e:
        name = t.get("name")
        msg = str(e)
        if not isinstance(name, str) or 'service "' in msg:
            raise
        if msg.startswith("[service]"):
            raise ConfigError(f'[service "{name}"]' + msg[len("[service]"):]) from None
        raise ConfigError(f'{msg} (service "{name}")') from None


def _parse_service_entry(t: dict) -> Service:
    _check_keys("service", t, _SERVICE_KEYS)
    kind = _choice("service", t, "kind", ("unit", "timer", "container"))
    env = _get("service", t, "env", dict, {})
    if not all(isinstance(k, str) and isinstance(v, str) for k, v in env.items()):
        raise ConfigError("[service] key 'env' must map strings to strings")
    schedule = _get("service", t, "schedule", str, None)
    if kind == "timer" and schedule is None:
        raise ConfigError("[service] key 'schedule' is required when kind = \"timer\"")
    container = None
    if "container" in t:
        container = _parse_container(_get("service", t, "container", dict))
    if kind == "container" and container is None:
        raise ConfigError("[service] table 'container' is required when kind = \"container\"")
    workdir = _get("service", t, "workdir", str, ".")
    if ".." in Path(workdir).parts:
        raise ConfigError("[service] key 'workdir' must not contain '..' components")
    bind = _bind("service", t)
    bind_env = _get("service", t, "bind_env", str, None)
    if bind_env is not None and not _BIND_ENV_RE.fullmatch(bind_env):
        raise ConfigError(f"[service] key 'bind_env' = {bind_env!r} must match [A-Za-z_][A-Za-z0-9_]*")
    if "bind" in t and kind == "timer":
        raise ConfigError("[service] key 'bind' is not valid for kind = \"timer\"")
    if "bind" in t and kind == "unit" and bind_env is None:
        raise ConfigError(
            "[service] key 'bind' needs 'bind_env' for kind = \"unit\" "
            "(the env var the service reads its addresses from)")
    if "bind" in t and kind == "container" and _get("service", t, "port", int, None) is None:
        raise ConfigError("[service] key 'bind' needs 'port' for kind = \"container\" (nothing is published without it)")
    if bind_env is not None and kind != "unit":
        raise ConfigError("[service] key 'bind_env' is only valid for kind = \"unit\"")
    return Service(
        name=_name("service", t),
        cls=_choice("service", t, "class", ("writer", "standby")),
        kind=kind,
        repo=_get("service", t, "repo", str, None),
        workdir=workdir,
        command=_get("service", t, "command", str),
        schedule=schedule,
        venv=_get("service", t, "venv", bool, False),
        env=dict(env),
        env_file_secret=_get("service", t, "env_file_secret", str, None),
        secrets=_str_list("service", t, "secrets", []),
        port=_port("service", t, "port", None),
        container=container,
        bind=bind,
        bind_env=bind_env,
    )


def _parse_backup(t: dict, home: Path) -> Backup:
    keys = {"target_host", "target_user", "target_path", "paths", "schedule",
            "password_secret", "restic_version", "restic_sha256",
            "transport", "rclone_version", "rclone_sha256"}
    _check_keys("backup", t, keys)
    transport = _get("backup", t, "transport", str, "sftp")
    if transport not in TRANSPORTS:
        raise ConfigError(f"[backup] key 'transport' must be one of {', '.join(TRANSPORTS)}, got '{transport}'")
    rclone_version = _get("backup", t, "rclone_version", str, "")
    rclone_sha256 = _get("backup", t, "rclone_sha256", str, "")
    if transport == "rclone":
        for k, v in (("rclone_version", rclone_version), ("rclone_sha256", rclone_sha256)):
            if not v:
                raise ConfigError(f"[backup] missing required key '{k}' (transport = \"rclone\")")
    return Backup(
        target_host=_get("backup", t, "target_host", str),
        target_user=_get("backup", t, "target_user", str),
        target_path=_get("backup", t, "target_path", str),
        paths=[_path(p, home) for p in _str_list("backup", t, "paths")],
        schedule=_get("backup", t, "schedule", str),
        password_secret=_get("backup", t, "password_secret", str),
        restic_version=_get("backup", t, "restic_version", str),
        restic_sha256=_get("backup", t, "restic_sha256", str),
        transport=transport,
        rclone_version=rclone_version,
        rclone_sha256=rclone_sha256,
    )


def _unique(section: str, names: list[str]) -> None:
    seen: set[str] = set()
    for n in names:
        if n in seen:
            raise ConfigError(f"[{section}] duplicate name '{n}'")
        seen.add(n)


def _validate_references(cfg: Config) -> None:
    repos = {r.name for r in cfg.repos}
    containers = {s.name for s in cfg.services if s.kind == "container"}

    def need_secret(where: str, key: str, name: str | None) -> None:
        if name is not None and name not in cfg.secrets:
            raise ConfigError(f"[{where}] key '{key}' refers to undefined secret '{name}'")

    for r in cfg.repos:
        need_secret("repo", "token_secret", r.token_secret)
    for o in cfg.operators:
        if o.upstream not in containers:
            raise ConfigError(
                f"[operator] key 'upstream' = '{o.upstream}' is not a defined container service")
        need_secret("operator", "htpasswd_secret", o.htpasswd_secret)
        up = next(s for s in cfg.services if s.name == o.upstream)
        if up.port is not None:
            raise ConfigError(
                f'[service "{up.name}"] key \'port\' is set but it is the upstream of an operator; '
                "an operator upstream is reached through its TLS front; publishing it would bypass auth")
    for s in cfg.services:
        where = f'service "{s.name}"'
        if s.repo is not None and s.repo not in repos:
            raise ConfigError(f"[{where}] key 'repo' refers to undefined repo '{s.repo}'")
        if s.container is not None and s.container.build_repo not in repos:
            raise ConfigError(
                f"[service.container] key 'build_repo' refers to undefined repo "
                f"'{s.container.build_repo}' ({where})")
        need_secret(where, "env_file_secret", s.env_file_secret)
        for name in s.secrets:
            need_secret(where, "secrets", name)
    if cfg.backup is not None:
        need_secret("backup", "password_secret", cfg.backup.password_secret)


def load_config(path: Path, home: Path | None = None) -> Config:
    """Parse and validate the TOML at `path`; `~` expands against `home`."""
    home = Path.home() if home is None else home
    try:
        text = Path(path).read_text()
    except UnicodeDecodeError:
        raise ConfigError("config file is not valid UTF-8") from None
    except OSError as e:
        raise ConfigError(f"cannot read config: {e.strerror or type(e).__name__}") from None
    try:
        raw = tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"invalid TOML: {e}") from e

    _check_keys("config", raw, {"instance", "repo", "operator", "service", "secret", "backup", "commit",
                                "spellbook"})

    inst = _single(raw, "instance", True)
    _check_keys("instance", inst, {"name", "host_name", "host_ip", "wait_for_address"})
    instance = Instance(
        name=_name("instance", inst),
        host_name=_hostname("instance", inst, "host_name"),
        host_ip=_ip("instance", inst, "host_ip"),
        wait_for_address=_wait_address(inst),
    )

    secrets: dict[str, Secret] = {}
    for t in _tables(raw, "secret", required=False):
        _check_keys("secret", t, {"name", "path"})
        name = _name("secret", t)
        if name in secrets:
            raise ConfigError(f"[secret] duplicate name '{name}'")
        secrets[name] = Secret(name, _path(_get("secret", t, "path", str), home))

    repos = [_parse_repo(t, home) for t in _tables(raw, "repo", required=False)]
    operators = [_parse_operator(t, home) for t in _tables(raw, "operator", required=False)]
    services = [_parse_service(t) for t in _tables(raw, "service")]
    _unique("repo", [r.name for r in repos])
    _unique("operator", [o.name for o in operators])
    for s in services:
        if s.name.startswith(SPELLBOOK_PREFIX):
            raise ConfigError(f"[service] name '{s.name}': the '{SPELLBOOK_PREFIX}' prefix is reserved "
                              "for operator Spellbooks")
    _unique("service", [s.name for s in services])

    st = _single(raw, "spellbook", False)
    spellbook = _parse_spellbook(st) if st is not None else None
    with_sb = [o for o in operators if o.spellbook is not None]
    if with_sb and spellbook is None:
        raise ConfigError(f"[operator] '{with_sb[0].name}' has a spellbook but there is no [spellbook] "
                          "section (ttyd_version, ttyd_sha256)")
    services += [_spellbook_service(o, home) for o in with_sb]

    bt = _single(raw, "backup", False)
    backup = _parse_backup(bt, home) if bt is not None else None

    ct = _single(raw, "commit", True)
    _check_keys("commit", ct, {"writes_committed", "push_path_configured"})
    commit = Commit(
        writes_committed=_get("commit", ct, "writes_committed", bool),
        push_path_configured=_get("commit", ct, "push_path_configured", bool),
    )

    cfg = Config(instance, repos, operators, services, secrets, backup, commit, spellbook)
    _validate_references(cfg)
    return cfg
