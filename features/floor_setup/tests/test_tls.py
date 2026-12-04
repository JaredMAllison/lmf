"""TLS step tests: openssl really runs (RecordingRunner passes it through)."""
import dataclasses
import os
import stat

import pytest

from features.floor_setup.config import Config, Instance
from features.floor_setup.core import Ctx, RecordingRunner
from features.floor_setup import tls


def make_ctx(tmp_path, ip="192.0.2.10", dry=False):
    inst = Instance("example", "floor-host", ip)
    cfg = Config(instance=inst, repos=[], operators=[], services=[],
                 secrets={}, backup=None, commit=None)
    return Ctx(cfg, tmp_path, RecordingRunner(), dry=dry)


def with_ip(ctx, ip):
    inst = dataclasses.replace(ctx.cfg.instance, host_ip=ip)
    return Ctx(dataclasses.replace(ctx.cfg, instance=inst), ctx.home, ctx.runner, ctx.dry)


def step(ctx):
    return tls.tls_steps(ctx.cfg)[0]


def san(ctx):
    crt, _ = tls.server_cert_paths(ctx)
    return ctx.runner.run(["openssl", "x509", "-noout", "-ext", "subjectAltName", "-in", str(crt)]).stdout


def test_creates_ca_and_server_cert(tmp_path):
    ctx = make_ctx(tmp_path)
    assert step(ctx).apply(ctx).state == "installed"
    crt, key = tls.server_cert_paths(ctx)
    out = san(ctx)
    assert "DNS:floor-host" in out and "IP Address:192.0.2.10" in out
    ca = tls.ca_cert_path(ctx)
    r = ctx.runner.run(["openssl", "verify", "-CAfile", str(ca), str(crt)])
    assert r.returncode == 0, r.stderr
    for k in (key, ca.parent / "ca.key"):
        assert stat.S_IMODE(k.stat().st_mode) == 0o600
    assert ca == tmp_path / ".config/lmf/tls/ca.crt"


def test_no_key_material_in_commands(tmp_path):
    ctx = make_ctx(tmp_path)
    step(ctx).apply(ctx)
    assert all("PRIVATE KEY" not in a for c in ctx.runner.calls for a in c)


def test_second_apply_unchanged(tmp_path):
    ctx = make_ctx(tmp_path)
    step(ctx).apply(ctx)
    d = tmp_path / ".config/lmf/tls"
    before = {p.name: p.read_bytes() for p in d.iterdir()}
    assert step(ctx).apply(ctx).state == "unchanged"
    assert {p.name: p.read_bytes() for p in d.iterdir()} == before


def test_ip_change_reissues_server_keeps_ca(tmp_path):
    ctx = make_ctx(tmp_path)
    step(ctx).apply(ctx)
    crt, _ = tls.server_cert_paths(ctx)
    ca_before, crt_before = tls.ca_cert_path(ctx).read_bytes(), crt.read_bytes()
    ctx2 = with_ip(ctx, "192.0.2.77")
    assert step(ctx2).apply(ctx2).state == "installed"
    assert crt.read_bytes() != crt_before
    assert "IP Address:192.0.2.77" in san(ctx2) and "192.0.2.10" not in san(ctx2)
    assert tls.ca_cert_path(ctx).read_bytes() == ca_before
    assert ctx.runner.run(["openssl", "verify", "-CAfile", str(tls.ca_cert_path(ctx)), str(crt)]).returncode == 0


def test_expiring_server_cert_reissued(tmp_path, monkeypatch):
    ctx = make_ctx(tmp_path)
    monkeypatch.setattr(tls, "SERVER_DAYS", 10)
    step(ctx).apply(ctx)
    monkeypatch.undo()
    crt, _ = tls.server_cert_paths(ctx)
    old = crt.read_bytes()
    assert step(ctx).apply(ctx).state == "installed"
    assert crt.read_bytes() != old
    assert step(ctx).apply(ctx).state == "unchanged"


def test_plan_writes_nothing(tmp_path):
    ctx = make_ctx(tmp_path, dry=True)
    assert step(ctx).plan(ctx).state.startswith("would change")
    assert not (tmp_path / ".config").exists()


def test_plan_unchanged_when_current(tmp_path):
    ctx = make_ctx(tmp_path)
    step(ctx).apply(ctx)
    assert step(ctx).plan(ctx).state == "unchanged"


def test_openssl_failure_reports_failed(tmp_path):
    import subprocess
    ctx = make_ctx(tmp_path)
    ctx.runner.passthrough = set()
    ctx.runner.responses[("openssl",)] = subprocess.CompletedProcess([], 1, "", "boom\nbad thing")
    r = step(ctx).apply(ctx)
    assert r.state.startswith("failed (") and "bad thing" in r.state
