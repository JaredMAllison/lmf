"""Spellbook: config, ttyd install, socket folder, unit, nginx location, compose mount."""
import hashlib
import json
import platform
import shlex
import subprocess
from dataclasses import replace
from pathlib import Path

import pytest
import yaml

from features.floor_setup import containers, spellbook, units
from features.floor_setup.config import (
    Commit, Config, ConfigError, Instance, Operator, OperatorSpellbook, Secret, Spellbook,
    load_config)
from features.floor_setup.core import Ctx, RecordingRunner
from features.floor_setup.tests.test_containers import (
    PODMAN_OK, _recreates, compose, csvc, git, make as make_containers, run_all)

EXAMPLE = Path(__file__).resolve().parent.parent / "example.toml"
BIN = b"#!/bin/sh\necho ttyd\n"
SHA = hashlib.sha256(BIN).hexdigest()


def _variant(tmp_path, old, new):
    text = EXAMPLE.read_text()
    assert old in text, old
    p = tmp_path / "cfg.toml"
    p.write_text(text.replace(old, new, 1))
    return p


# ---- config ----

def test_example_spellbook_becomes_a_standby_unit_on_a_socket(tmp_path):
    cfg = load_config(EXAMPLE, home=tmp_path)
    alice = next(o for o in cfg.operators if o.name == "alice")
    assert alice.spellbook.workdir == tmp_path / "vault"
    assert cfg.spellbook.ttyd_version == "1.7.7"
    s = next(s for s in cfg.services if s.name == "spellbook-alice")
    assert (s.cls, s.kind, s.port, s.container) == ("standby", "unit", None, None)
    argv = shlex.split(s.command)
    assert argv[0] == str(tmp_path / ".local/bin/ttyd")
    assert argv[argv.index("-i") + 1] == str(tmp_path / ".local/state/lmf/spellbook/alice.sock")
    assert argv[argv.index("-b") + 1] == "/spellbook"
    assert "-W" in argv and "-p" not in argv          # writable, and never a TCP port
    assert argv[-2:] == ["/bin/bash", "-l"]
    assert s.env == {"OPERATOR": "alice"}


def test_spellbook_without_section_is_an_error(tmp_path):
    text = EXAMPLE.read_text()
    start = text.index("\n[spellbook]")
    end = text.index("\n[commit]")
    p = tmp_path / "cfg.toml"
    p.write_text(text[:start] + text[end:])
    with pytest.raises(ConfigError, match=r"no \[spellbook\] section"):
        load_config(p, home=tmp_path)


def test_no_operator_spellbook_means_no_unit(tmp_path):
    text = EXAMPLE.read_text()
    start = text.index("[operator.spellbook]")
    end = text.index("[[secret]]")
    p = tmp_path / "cfg.toml"
    p.write_text(text[:start] + text[end:])
    cfg = load_config(p, home=tmp_path)
    assert not any(s.name.startswith("spellbook-") for s in cfg.services)


@pytest.mark.parametrize("old,new,needle", [
    ('ttyd_sha256 = "8a21', 'ttyd_sha256 = "zz21', "64 hex"),
    ('ttyd_version = "1.7.7"', 'ttyd_version = "1.7.7; rm"', "dotted version"),
    ('workdir = "~/vault"', 'workdir = "vault"', "absolute"),
    ('command = "/bin/bash -l"', 'command = "  "', "must not be empty"),
    ('command = "/bin/bash -l"', 'command = "bash \'unclosed"', "cannot be parsed"),
    ('env = { OPERATOR = "alice" }', 'env = { OPERATOR = 1 }', "must be str"),
    ('env = { OPERATOR = "alice" }', 'colour = "x"', "colour"),
])
def test_spellbook_config_errors(tmp_path, old, new, needle):
    with pytest.raises(ConfigError, match=needle):
        load_config(_variant(tmp_path, old, new), home=tmp_path)


def test_spellbook_prefix_is_reserved(tmp_path):
    with pytest.raises(ConfigError, match="reserved"):
        load_config(_variant(tmp_path, 'name = "surfacing"', 'name = "spellbook-x"'), home=tmp_path)


def test_socket_path_too_long_is_an_error(tmp_path):
    home = tmp_path / ("h" * 90)
    with pytest.raises(ConfigError, match="longer than 107 bytes"):
        load_config(EXAMPLE, home=home)


def test_unit_renders_ttyd_with_env(tmp_path):
    cfg = load_config(EXAMPLE, home=tmp_path)
    s = next(s for s in cfg.services if s.name == "spellbook-alice")
    files = units._render(Ctx(cfg, tmp_path, RecordingRunner(), dry=False), s)
    text = files["lmf-example-spellbook-alice.service"]
    assert f"ExecStart={tmp_path}/.local/bin/ttyd -W -i {tmp_path}/.local/state/lmf/spellbook/alice.sock" in text
    assert 'Environment="OPERATOR=alice"' in text
    assert "WantedBy=default.target" in text


# ---- ttyd install + socket folder ----

class CurlRunner(RecordingRunner):
    def __init__(self, blob=BIN):
        super().__init__()
        self.blob = blob

    def run(self, argv, **kw):
        if argv[0] == "curl":
            self.calls.append(list(argv))
            Path(argv[argv.index("-o") + 1]).write_bytes(self.blob)
            return subprocess.CompletedProcess(argv, 0, "", "")
        return super().run(argv, **kw)


def _sb_ctx(tmp_path, sha=SHA, runner=None):
    cfg = Config(instance=Instance("t", "h", "192.0.2.1"), repos=[],
                 operators=[Operator("alice", 9443, "web", "htp",
                                     spellbook=OperatorSpellbook(tmp_path / "v", "/bin/bash -l", {}))],
                 services=[], secrets={}, backup=None, commit=Commit(True, True),
                 spellbook=Spellbook("1.7.7", sha))
    return Ctx(cfg, tmp_path, runner or CurlRunner(), dry=False)


def test_ttyd_download_verified_then_idempotent(tmp_path, monkeypatch):
    monkeypatch.setattr(platform, "machine", lambda: "x86_64")
    ctx = _sb_ctx(tmp_path, sha="0" * 64)
    assert spellbook.TtydStep().apply(ctx).state == "failed (checksum)"
    assert not (tmp_path / ".local/bin/ttyd").exists()
    ctx = _sb_ctx(tmp_path)
    assert spellbook.TtydStep().apply(ctx).state == "installed"
    url = next(c for c in ctx.runner.calls if c[0] == "curl")[-1]
    assert url == "https://github.com/tsl0922/ttyd/releases/download/1.7.7/ttyd.x86_64"
    p = tmp_path / ".local/bin/ttyd"
    assert p.read_bytes() == BIN and (p.stat().st_mode & 0o777) == 0o755
    n = len(ctx.runner.calls)
    assert spellbook.TtydStep().apply(ctx).state == "unchanged"
    assert len(ctx.runner.calls) == n


def test_ttyd_unsupported_arch(tmp_path, monkeypatch):
    monkeypatch.setattr(platform, "machine", lambda: "riscv64")
    assert spellbook.TtydStep().apply(_sb_ctx(tmp_path)).state == "failed (unsupported arch riscv64)"


def test_socket_dir_owner_only_and_plan_writes_nothing(tmp_path):
    ctx = _sb_ctx(tmp_path)
    d = tmp_path / ".local/state/lmf/spellbook"
    assert spellbook.SocketDirStep().plan(ctx).state.startswith("would change")
    assert not d.exists()
    assert spellbook.SocketDirStep().apply(ctx).state == "installed"
    assert (d.stat().st_mode & 0o777) == 0o700
    assert spellbook.SocketDirStep().apply(ctx).state == "unchanged"
    d.chmod(0o755)
    assert spellbook.SocketDirStep().apply(ctx).state == "installed"
    assert (d.stat().st_mode & 0o777) == 0o700


def test_no_spellbook_no_steps(tmp_path):
    ctx = _sb_ctx(tmp_path)
    cfg = replace(ctx.cfg, operators=[Operator("alice", 9443, "web", "htp")])
    assert spellbook.spellbook_steps(cfg) == []


# ---- nginx front + compose ----

def _with_spellbook(ctx, tmp_path):
    op = replace(ctx.cfg.operators[0],
                 spellbook=OperatorSpellbook(tmp_path / "v", "/bin/bash -l", {}))
    ctx.cfg.operators[0] = op
    return ctx


def test_front_proxies_spellbook_to_socket_with_websocket(tmp_path):
    ctx = _with_spellbook(make_containers(tmp_path), tmp_path)
    run_all(ctx)
    conf = (tmp_path / ".config/lmf/nginx/alice.conf").read_text()
    loc = conf[conf.index("location /spellbook/"):]
    assert "proxy_pass http://unix:/run/spellbook/alice.sock;" in loc
    assert "proxy_set_header Upgrade $http_upgrade;" in loc
    assert 'proxy_set_header Connection "upgrade";' in loc
    assert "$$" not in conf
    # the spellbook location sits inside the auth'd server, before the catch-all
    assert conf.index("auth_basic_user_file") < conf.index("location /spellbook/") < conf.index("location / {")
    vols = yaml.safe_load(compose(tmp_path))["services"]["nginx-alice"]["volumes"]
    assert f"{tmp_path}/.local/state/lmf/spellbook:/run/spellbook:ro" in vols


def test_front_without_spellbook_is_unchanged(tmp_path):
    ctx = make_containers(tmp_path)
    run_all(ctx)
    conf = (tmp_path / ".config/lmf/nginx/alice.conf").read_text()
    assert "location /spellbook/" not in conf
    assert "        proxy_set_header X-Forwarded-Proto $scheme;\n    }\n}\n" in conf
    assert "auth_basic_user_file /etc/nginx/htpasswd;\n\n    location / {" in conf
    vols = yaml.safe_load(compose(tmp_path))["services"]["nginx-alice"]["volumes"]
    assert not any(v.endswith(":/run/spellbook:ro") for v in vols)


def test_rebuilt_upstream_recreates_its_front(tmp_path):
    """nginx resolves the upstream once; a rebuilt upstream gets a new address (502 otherwise)."""
    ctx = make_containers(tmp_path)
    run_all(ctx)
    repo = tmp_path / "app"
    (repo / "x").write_text("new\n")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "change")
    ctx.runner.calls.clear()
    rows = run_all(ctx, apply=False)
    assert "force-recreate nginx-alice" in rows["containers up"].state
    run_all(ctx)
    rc = _recreates(ctx)
    assert len(rc) == 1 and rc[0][-1] == "nginx-alice"
    ctx.runner.calls.clear()
    run_all(ctx)
    assert ctx.runner.mutating_calls() == []


def test_client_options_become_ttyd_t_flags_before_the_command(tmp_path):
    cfg = load_config(EXAMPLE, home=tmp_path)
    s = next(s for s in cfg.services if s.name == "spellbook-alice")
    argv = shlex.split(s.command)
    ts = [argv[i + 1] for i, a in enumerate(argv) if a == "-t"]
    assert ts == ["titleFixed=Spellbook", "fontSize=15",
                  'theme={"background":"#101010","foreground":"#d0d0d0"}']
    assert argv[-2:] == ["/bin/bash", "-l"]
    text = units._render(Ctx(cfg, tmp_path, RecordingRunner(), dry=False), s)["lmf-example-spellbook-alice.service"]
    exec_line = next(l for l in text.splitlines() if l.startswith("ExecStart="))
    assert shlex.split(exec_line[len("ExecStart="):])[:len(argv)] == argv


@pytest.mark.parametrize("old,new,needle", [
    ('fontSize = "15"', '"font-size" = "15"', "must match"),
    ('fontSize = "15"', 'fontSize = 15', "must be str"),
])
def test_client_option_errors(tmp_path, old, new, needle):
    with pytest.raises(ConfigError, match=needle):
        load_config(_variant(tmp_path, old, new), home=tmp_path)


def test_css_is_injected_by_the_front(tmp_path):
    ctx = make_containers(tmp_path)
    op = replace(ctx.cfg.operators[0], spellbook=OperatorSpellbook(
        tmp_path / "v", "/bin/bash -l", {}, css=".xterm-viewport{scrollbar-width:thin}"))
    ctx.cfg.operators[0] = op
    run_all(ctx)
    conf = (tmp_path / ".config/lmf/nginx/alice.conf").read_text()
    loc = conf[conf.index("location /spellbook/"):conf.index("location / {")]
    assert 'proxy_set_header Accept-Encoding "";' in loc
    assert "sub_filter '</head>' '<style>.xterm-viewport{scrollbar-width:thin}</style></head>';" in loc


def test_no_css_no_sub_filter(tmp_path):
    ctx = _with_spellbook(make_containers(tmp_path), tmp_path)
    run_all(ctx)
    assert "sub_filter" not in (tmp_path / ".config/lmf/nginx/alice.conf").read_text()


@pytest.mark.parametrize("bad", ["a'b", "a$host", "</style><script>", "a\\b", "  "])
def test_css_rejects_what_would_break_out(tmp_path, bad):
    p = _variant(tmp_path, 'css = ".xterm-viewport{scrollbar-width:thin;scrollbar-color:#303030 #101010}"',
                 "css = " + json.dumps(bad))
    with pytest.raises(ConfigError, match="css"):
        load_config(p, home=tmp_path)
