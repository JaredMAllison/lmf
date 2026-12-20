"""Config loading tests. Real files via tmp_path, no mocks."""
from pathlib import Path

import pytest

from features.floor_setup.config import ConfigError, load_config

EXAMPLE = Path(__file__).resolve().parent.parent / "example.toml"


def _variant(tmp_path, old, new):
    text = EXAMPLE.read_text()
    assert old in text, old
    p = tmp_path / "cfg.toml"
    p.write_text(text.replace(old, new, 1))
    return p


def test_example_config_loads():
    cfg = load_config(EXAMPLE)
    assert any(s.cls == "writer" for s in cfg.services)
    assert any(s.cls == "standby" for s in cfg.services)
    assert cfg.commit.writes_committed is False


def test_unknown_key_names_section_and_key(tmp_path):
    p = _variant(tmp_path, 'name = "surfacing"', 'name = "surfacing"\ncolour = "x"')
    with pytest.raises(ConfigError) as e:
        load_config(p)
    assert "service" in str(e.value) and "colour" in str(e.value)


def test_missing_required_field(tmp_path):
    p = _variant(tmp_path, 'class = "writer"               # "writer" or "standby"\n', "")
    with pytest.raises(ConfigError) as e:
        load_config(p)
    assert "class" in str(e.value)


def test_wrong_type(tmp_path):
    p = _variant(tmp_path, "tls_port = 9443", 'tls_port = "9443"')
    with pytest.raises(ConfigError) as e:
        load_config(p)
    assert "tls_port" in str(e.value)


@pytest.mark.parametrize(
    "old,new,needle",
    [
        ('repo = "vault"                 # optional: repo this service', 'repo = "nope"                 # x', "nope"),
        ('upstream = "cockpit"', 'upstream = "ghost"', "ghost"),
        ('secrets = ["git_token"]', 'secrets = ["missing_secret"]', "missing_secret"),
        ('password_secret = "backup_password"', 'password_secret = "nosuch"', "nosuch"),
    ],
)
def test_references_resolve(tmp_path, old, new, needle):
    p = _variant(tmp_path, old, new)
    with pytest.raises(ConfigError) as e:
        load_config(p)
    assert needle in str(e.value)


def test_upstream_must_be_container(tmp_path):
    p = _variant(tmp_path, 'upstream = "cockpit"', 'upstream = "webhook"')
    with pytest.raises(ConfigError) as e:
        load_config(p)
    assert "webhook" in str(e.value)


def test_operator_upstream_must_not_publish_a_port(tmp_path):
    """B2: publishing the upstream would bypass its TLS front (auth)."""
    p = _variant(tmp_path, 'command = "serve"\n', 'command = "serve"\nport = 9100\n')
    with pytest.raises(ConfigError) as e:
        load_config(p)
    msg = str(e.value)
    assert 'service "cockpit"' in msg and "key 'port'" in msg and "TLS front" in msg


def test_non_upstream_container_may_publish_a_port(tmp_path):
    text = EXAMPLE.read_text()
    extra = ('\n[[service]]\nname = "other"\nclass = "standby"\nkind = "container"\n'
             'repo = "cockpit"\ncommand = "serve"\nport = 9101\n[service.container]\n'
             'build_repo = "cockpit"\ndockerfile = "Dockerfile"\ninternal_port = 8081\n')
    p = tmp_path / "cfg.toml"
    p.write_text(text + extra)
    assert [s.port for s in load_config(p).services if s.name == "other"] == [9101]


def test_ports_must_be_unprivileged(tmp_path):
    p = _variant(tmp_path, "tls_port = 9443", "tls_port = 443")
    with pytest.raises(ConfigError) as e:
        load_config(p)
    assert "1024" in str(e.value)


def test_tilde_expands_against_home(tmp_path):
    cfg = load_config(EXAMPLE, home=tmp_path)
    vault = next(r for r in cfg.repos if r.name == "vault")
    assert vault.path == tmp_path / "vault"


def test_repo_url_with_credentials_rejected(tmp_path):
    p = _variant(
        tmp_path,
        "https://git.example.invalid/example/vault.git",
        "https://alice:tok@git.example.invalid/example/vault.git",
    )
    with pytest.raises(ConfigError) as e:
        load_config(p)
    assert "[repo]" in str(e.value) and "url" in str(e.value)


@pytest.mark.parametrize("old,new", [
    ('name = "surfacing"', 'name = "../evil"'),
    ('name = "surfacing"', 'name = "a\\nb"'),
    ('name = "surfacing"', 'name = ".."'),
    ('name = "surfacing"', 'name = "evil\\n"'),
])
def test_unit_name_path_escape_rejected(tmp_path, old, new):
    with pytest.raises(ConfigError) as e:
        load_config(_variant(tmp_path, old, new))
    assert "name" in str(e.value)


@pytest.mark.parametrize("old,new,key", [
    ('host_name = "floor-host"', 'host_name = "a\\nb"', "host_name"),
    ('host_name = "floor-host"', 'host_name = "a\\n"', "host_name"),
    ('host_name = "floor-host"', 'host_name = "a/b"', "host_name"),
    ('host_name = "floor-host"', 'host_name = "a,b"', "host_name"),
    ('host_name = "floor-host"', 'host_name = "a=b"', "host_name"),
    ('host_name = "floor-host"', 'host_name = "-a"', "host_name"),
    ('host_name = "floor-host"', 'host_name = "a..b"', "host_name"),
    ('host_ip = "192.0.2.10"', 'host_ip = "300.1.1.1"', "host_ip"),
    ('host_ip = "192.0.2.10"', 'host_ip = "192.0.2.10\\n"', "host_ip"),
    ('host_ip = "192.0.2.10"', 'host_ip = "fe80::1%eth0"', "host_ip"),
    ('host_ip = "192.0.2.10"', 'host_ip = "fe80::1%a\\nb"', "host_ip"),
    ('host_ip = "192.0.2.10"', 'host_ip = "fe80::1%a,DNS:x"', "host_ip"),
])
def test_bad_instance_host_rejected(tmp_path, old, new, key):
    with pytest.raises(ConfigError) as e:
        load_config(_variant(tmp_path, old, new))
    assert "instance" in str(e.value) and key in str(e.value)


@pytest.mark.parametrize("name", ["example", "floor.example.invalid"])
def test_valid_host_name_accepted(tmp_path, name):
    cfg = load_config(_variant(tmp_path, 'host_name = "floor-host"', f'host_name = "{name}"'))
    assert cfg.instance.host_name == name and cfg.instance.host_ip == "192.0.2.10"


def test_plain_ipv6_accepted(tmp_path):
    cfg = load_config(_variant(tmp_path, 'host_ip = "192.0.2.10"', 'host_ip = "2001:db8::1"'))
    assert cfg.instance.host_ip == "2001:db8::1"


# ---- final fix wave -------------------------------------------------------

def test_service_errors_name_the_entry(tmp_path):
    """M4"""
    p = _variant(tmp_path, 'class = "writer"               # "writer" or "standby"\n', "")
    with pytest.raises(ConfigError) as e:
        load_config(p)
    assert '[service "surfacing"]' in str(e.value) and "class" in str(e.value)
    p = _variant(tmp_path, 'secrets = ["git_token"]', 'secrets = ["missing_secret"]')
    with pytest.raises(ConfigError) as e:
        load_config(p)
    assert '[service "surfacing"]' in str(e.value)


@pytest.mark.parametrize("old,new,needle", [
    ('path = "~/vault"                                 # checkout', 'path = "vault"                                 # checkout', "path"),
    ('branch = "main"                                  # branch', 'branch = "-evil"                                  # branch', "branch"),
    ('branch = "main"                                  # branch', 'branch = "a b"                                  # branch', "branch"),
    ('branch = "main"                                  # branch', 'branch = "a\\tb"                                  # branch', "branch"),
])
def test_repo_path_and_branch_validated(tmp_path, old, new, needle):
    """M5"""
    p = _variant(tmp_path, old, new)
    with pytest.raises(ConfigError) as e:
        load_config(p)
    assert "[repo]" in str(e.value) and needle in str(e.value)


def test_container_user_and_context_parse(tmp_path):
    """I4, K1"""
    p = _variant(tmp_path, 'internal_port = 8080 ', 'user = "0:0"\ncontext = "sub/dir"\ninternal_port = 8080 ')
    c = next(s for s in load_config(p).services if s.container).container
    assert c.user == "0:0" and c.context == "sub/dir"
    assert next(s for s in load_config(EXAMPLE).services if s.container).container.user is None


@pytest.mark.parametrize("key,val", [
    ("user", "root:"), ("user", "0:0:0"), ("user", "a b"),
    ("context", "../x"), ("context", "/abs"), ("context", "a/../b"), ("context", ""),
])
def test_container_user_and_context_rejected(tmp_path, key, val):
    p = _variant(tmp_path, 'internal_port = 8080 ', f'{key} = "{val}"\ninternal_port = 8080 ')
    with pytest.raises(ConfigError) as e:
        load_config(p)
    assert "service.container" in str(e.value) and f"'{key}'" in str(e.value)
    assert 'service "cockpit"' in str(e.value)


def test_unreadable_config_is_a_config_error(tmp_path):
    """I6"""
    p = tmp_path / "bad.toml"
    p.write_bytes(b"\xff\xfe\x00bad")
    with pytest.raises(ConfigError) as e:
        load_config(p)
    assert "UTF-8" in str(e.value)
    with pytest.raises(ConfigError):
        load_config(tmp_path / "missing.toml")


# --- bind addresses and wait_for_address -----------------------------------

def test_bind_defaults_to_any():
    cfg = load_config(EXAMPLE)
    assert all(s.bind == ("0.0.0.0",) for s in cfg.services)
    assert all(o.bind == ("0.0.0.0",) for o in cfg.operators)
    assert cfg.instance.wait_for_address is None


def test_bind_rejects_non_ip(tmp_path):
    p = _variant(tmp_path, 'port = 7832 ', 'bind = ["deck"]\nbind_env = "X_BIND"\nport = 7832 ')
    with pytest.raises(ConfigError, match="bind"):
        load_config(p)


def test_unit_bind_requires_bind_env(tmp_path):
    p = _variant(tmp_path, 'port = 7832 ', 'bind = ["127.0.0.1"]\nport = 7832 ')
    with pytest.raises(ConfigError, match="bind_env"):
        load_config(p)


def test_unit_bind_with_env_loads(tmp_path):
    p = _variant(tmp_path, 'port = 7832 ',
                 'bind = ["127.0.0.1", "198.51.100.1"]\nbind_env = "X_BIND"\nport = 7832 ')
    svc = next(s for s in load_config(p).services if s.name == "webhook")
    assert svc.bind == ("127.0.0.1", "198.51.100.1") and svc.bind_env == "X_BIND"


def test_bind_rejects_empty_and_duplicates(tmp_path):
    for bad in ('[]', '["127.0.0.1", "127.0.0.1"]'):
        p = _variant(tmp_path, 'port = 7832 ', f'bind = {bad}\nbind_env = "X_BIND"\nport = 7832 ')
        with pytest.raises(ConfigError, match="bind"):
            load_config(p)


def test_operator_bind_validated(tmp_path):
    p = _variant(tmp_path, "tls_port = 9443", 'tls_port = 9443\nbind = ["198.51.100.1"]')
    assert load_config(p).operators[0].bind == ("198.51.100.1",)
    p = _variant(tmp_path, "tls_port = 9443", 'tls_port = 9443\nbind = ["nope"]')
    with pytest.raises(ConfigError, match="bind"):
        load_config(p)


def test_wait_for_address_must_be_ipv4(tmp_path):
    p = _variant(tmp_path, 'host_ip = "192.0.2.10"', 'host_ip = "192.0.2.10"\nwait_for_address = "198.51.100.1"')
    assert load_config(p).instance.wait_for_address == "198.51.100.1"
    for bad in ("deck", "fd00::1"):
        p = _variant(tmp_path, 'host_ip = "192.0.2.10"', f'host_ip = "192.0.2.10"\nwait_for_address = "{bad}"')
        with pytest.raises(ConfigError, match="wait_for_address"):
            load_config(p)


def test_container_bind_requires_port(tmp_path):
    p = _variant(tmp_path, 'command = "serve"\n', 'command = "serve"\nbind = ["127.0.0.1"]\n')
    with pytest.raises(ConfigError, match="port"):
        load_config(p)


RESTIC_PIN = 'restic_sha256 = "0000000000000000000000000000000000000000000000000000000000000000"'


def test_backup_transport_defaults_to_sftp():
    assert load_config(EXAMPLE).backup.transport == "sftp"


def test_backup_transport_rclone_needs_pins(tmp_path):
    p = _variant(tmp_path, RESTIC_PIN, RESTIC_PIN + '\ntransport = "rclone"')
    with pytest.raises(ConfigError) as e:
        load_config(p)
    assert "rclone_version" in str(e.value)
    p = _variant(tmp_path, RESTIC_PIN, RESTIC_PIN + '\ntransport = "rclone"\nrclone_version = "1.0.0"\n'
                 'rclone_sha256 = "' + "1" * 64 + '"')
    b = load_config(p).backup
    assert (b.transport, b.rclone_version) == ("rclone", "1.0.0")


def test_backup_transport_unknown_rejected(tmp_path):
    p = _variant(tmp_path, RESTIC_PIN, RESTIC_PIN + '\ntransport = "ftp"')
    with pytest.raises(ConfigError) as e:
        load_config(p)
    assert "transport" in str(e.value) and "ftp" in str(e.value)
