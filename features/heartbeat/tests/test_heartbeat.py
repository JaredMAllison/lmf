"""heartbeat: a per-subject up/suspect/down machine that sends only on the edges."""
import http.server
import os
import socket
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

import pytest

import importlib.util

HERE = Path(__file__).resolve().parent.parent
# Load by path: the feature directory is itself a package named heartbeat.
_spec = importlib.util.spec_from_file_location("heartbeat_under_test", HERE / "heartbeat.py")
hb = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(hb)

SCRIPT = HERE / "heartbeat.py"


# --- the state machine ---------------------------------------------------------

def test_first_failure_is_suspect_no_event():
    s, ev = hb.step({"status": "up"}, False, 1000, 180)
    assert s["status"] == "suspect" and s["since"] == 1000 and ev is None


def test_sustained_failure_goes_down_once():
    s = {"status": "suspect", "since": 1000}
    s, ev = hb.step(s, False, 1179, 180); assert s["status"] == "suspect" and ev is None
    s, ev = hb.step(s, False, 1180, 180); assert s["status"] == "down" and ev == "down"
    s, ev = hb.step(s, False, 1240, 180); assert s["status"] == "down" and ev is None


def test_success_after_down_is_back():
    s, ev = hb.step({"status": "down", "since": 1000, "down_at": 1180}, True, 1600, 180)
    assert s["status"] == "up" and ev == "back"


def test_flap_inside_window_never_pages():
    s, events = {"status": "up"}, []
    for ok, t in [(False, 1000), (True, 1060), (False, 1120), (False, 1290)]:
        s, ev = hb.step(s, ok, t, 180); events.append(ev)
    assert events == [None] * 4
    s, ev = hb.step(s, False, 1300, 180)
    assert ev == "down"


def test_message_wording():
    t = datetime(2026, 1, 2, 12, 4).timestamp()
    assert hb.message("hostA", "down", {"since": t - 180, "down_at": t}, t, "Marlin") == \
        "Marlin: hostA stopped answering at 12:01."
    st = {"since": t, "down_at": t + 180}
    assert hb.message("hostA", "back", st, t + 540, "Marlin") == "Marlin: hostA is back (down 9 min)."
    assert hb.message("hostA", "back", st, t + 20, "Marlin") == "Marlin: hostA is back (down 1 min)."


# --- probes ----------------------------------------------------------------------

def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _http_server(code):
    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(code); self.end_headers()
        def log_message(self, *a):
            pass
    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def test_probe_schemes():
    with socket.socket() as ls:
        ls.bind(("127.0.0.1", 0)); ls.listen()
        assert hb.probe(f"tcp://127.0.0.1:{ls.getsockname()[1]}", timeout=2) is True
    assert hb.probe(f"tcp://127.0.0.1:{_free_port()}", timeout=2) is False
    ok, bad = _http_server(200), _http_server(500)
    try:
        assert hb.probe(f"http://127.0.0.1:{ok.server_port}/", timeout=2) is True
        assert hb.probe(f"http://127.0.0.1:{bad.server_port}/", timeout=2) is False
    finally:
        ok.shutdown(); bad.shutdown()
    with pytest.raises(ValueError):
        hb.probe("ftp://x")


def test_quiet_until(tmp_path):
    q = tmp_path / "q"
    assert hb.quiet_until(q, 1000) == 0
    q.write_text("garbage"); assert hb.quiet_until(q, 1000) == 0
    q.write_text("12345\n"); assert hb.quiet_until(q, 1000) == 12345
    for bad in ("nan", "inf", "-inf", str(1000 + 24 * 3600 + 1)):  # never silence forever
        q.write_text(bad); assert hb.quiet_until(q, 1000) == 0, bad


# --- the command line ------------------------------------------------------------

def _cfg(tmp_path, url, title="Marlin"):
    cfg = tmp_path / "hb.toml"
    cfg.write_text(f'title = "{title}"\nstate_dir = "{tmp_path / "state"}"\ndown_after_s = 180\nsos_config = "{tmp_path / "unused.toml"}"\n'
                   f'[[subject]]\nname = "hostA"\nurl = "{url}"\n')
    return cfg


def run(cfg, rec, now, *args):
    env = dict(os.environ, HEARTBEAT_SEND=f"record:{rec}")
    return subprocess.run([sys.executable, str(SCRIPT), "--config", str(cfg), "--now", str(now), *(args or ("check",))],
                          capture_output=True, text=True, env=env)


def _lines(rec):
    return rec.read_text().splitlines() if rec.exists() else []


def test_state_survives_restart(tmp_path):
    port = _free_port()
    cfg, rec = _cfg(tmp_path, f"tcp://127.0.0.1:{port}"), tmp_path / "sent"
    for now in (1000, 1200, 1300):  # each run is a fresh process: state must persist
        assert run(cfg, rec, now).returncode == 0
    assert [l for l in _lines(rec) if "stopped answering" in l] and len(_lines(rec)) == 1
    with socket.socket() as ls:
        ls.bind(("127.0.0.1", port)); ls.listen()
        run(cfg, rec, 1400); run(cfg, rec, 1460)
    assert len(_lines(rec)) == 2 and "is back" in _lines(rec)[1]


def test_quiet_expired_or_unreadable_alerts(tmp_path):
    url = f"tcp://127.0.0.1:{_free_port()}"
    for content, expect_sent in (("500", True), ("garbage", True), ("nan", True), ("inf", True),
                                 ("99999999999", True), ("2000", False)):
        d = tmp_path / content; d.mkdir()
        cfg, rec = _cfg(d, url), d / "sent"
        (d / "state").mkdir(); (d / "state" / "hostA.quiet").write_text(content)
        run(cfg, rec, 1000); run(cfg, rec, 1200)
        assert bool(_lines(rec)) is expect_sent, content
        assert '"down"' in (d / "state" / "hostA.json").read_text()


def test_quiet_command_writes_expiry(tmp_path):
    cfg = _cfg(tmp_path, "tcp://127.0.0.1:1")
    r = run(cfg, tmp_path / "sent", 1000, "quiet", "hostA", "15m")
    assert r.returncode == 0
    assert hb.quiet_until(tmp_path / "state" / "hostA.quiet", 1000) == 1000 + 900
    assert run(cfg, tmp_path / "sent", 1000, "quiet", "hostA", "25h").returncode == 2
    assert run(cfg, tmp_path / "sent", 1000, "quiet", "Nobody", "15m").returncode == 2
    assert run(cfg, tmp_path / "sent", 1000, "quiet", "hostA", "soon").returncode == 2


def test_send_failure_keeps_edge(tmp_path):
    cfg, rec = _cfg(tmp_path, f"tcp://127.0.0.1:{_free_port()}"), tmp_path / "sent"
    env = dict(os.environ, HEARTBEAT_SEND="fail")
    for now in (1000, 1200):
        r = subprocess.run([sys.executable, str(SCRIPT), "--config", str(cfg), "--now", str(now), "check"],
                           capture_output=True, text=True, env=env)
        assert r.returncode == 0
    assert "heartbeat: send failed (" in r.stdout
    assert '"down"' in (tmp_path / "state" / "hostA.json").read_text()


def test_failed_send_is_retried_once_next_run(tmp_path):
    cfg, rec = _cfg(tmp_path, f"tcp://127.0.0.1:{_free_port()}"), tmp_path / "sent"
    env = dict(os.environ, HEARTBEAT_SEND="fail")
    for now in (1000, 1200):
        subprocess.run([sys.executable, str(SCRIPT), "--config", str(cfg), "--now", str(now), "check"],
                       capture_output=True, text=True, env=env)
    run(cfg, rec, 1260); run(cfg, rec, 1320)
    assert _lines(rec) == ["Marlin: hostA stopped answering at " + datetime.fromtimestamp(1000).strftime("%H:%M") + "."]


def test_title_comes_from_config(tmp_path):
    cfg, rec = _cfg(tmp_path, f"tcp://127.0.0.1:{_free_port()}", title="Home"), tmp_path / "sent"
    run(cfg, rec, 1000); run(cfg, rec, 1200)
    assert _lines(rec)[0].startswith("Home: hostA stopped answering at ")


def test_back_message_counts_from_first_failure_through_the_cli(tmp_path):
    """Witnessed live 2026-12-07: a 5-minute outage was reported as 'down 1 min', because the
    back step cleared the start time before the message was written."""
    port = _free_port()
    cfg, rec = _cfg(tmp_path, f"tcp://127.0.0.1:{port}"), tmp_path / "sent"
    run(cfg, rec, 1000); run(cfg, rec, 1200)
    with socket.socket() as ls:
        ls.bind(("127.0.0.1", port)); ls.listen()
        run(cfg, rec, 1300)
    assert _lines(rec)[-1] == "Marlin: hostA is back (down 5 min)."


# --- the off-site dead-man switch ------------------------------------------------

def _counting_server(code=200):
    hits = []
    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            hits.append(self.path); self.send_response(code); self.end_headers()
        def log_message(self, *a):
            pass
    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, hits


def _dm_cfg(tmp_path, ping_url, self_check=None, mode=0o600):
    secret = tmp_path / "deadman-url"
    secret.write_text(ping_url + "\n"); secret.chmod(mode)
    cfg = tmp_path / "hb.toml"
    body = (f'title = "Marlin"\nstate_dir = "{tmp_path / "state"}"\nsos_config = "{tmp_path / "unused.toml"}"\n'
            f'[deadman]\nurl_secret = "{secret}"\n')
    if self_check:
        body += f'self_check = "{self_check}"\n'
    cfg.write_text(body)
    return cfg


def test_deadman_pings_when_the_self_check_answers(tmp_path):
    ping, hits = _counting_server()
    ok = _http_server(200)
    try:
        cfg = _dm_cfg(tmp_path, f"http://127.0.0.1:{ping.server_port}/abc-uuid",
                      self_check=f"http://127.0.0.1:{ok.server_port}/")
        r = run(cfg, tmp_path / "sent", 1000)
        assert r.returncode == 0 and hits == ["/abc-uuid"]
        assert r.stdout == ""                       # silent when all is well
    finally:
        ping.shutdown(); ok.shutdown()


def test_deadman_stays_silent_when_the_self_check_fails(tmp_path):
    ping, hits = _counting_server()
    try:
        cfg = _dm_cfg(tmp_path, f"http://127.0.0.1:{ping.server_port}/abc-uuid",
                      self_check=f"http://127.0.0.1:{_free_port()}/")
        r = run(cfg, tmp_path / "sent", 1000)
        assert hits == [] and "self check failed" in r.stdout
    finally:
        ping.shutdown()


def test_deadman_without_a_self_check_always_pings(tmp_path):
    ping, hits = _counting_server()
    try:
        run(_dm_cfg(tmp_path, f"http://127.0.0.1:{ping.server_port}/x"), tmp_path / "sent", 1000)
        assert hits == ["/x"]
    finally:
        ping.shutdown()


def test_deadman_refuses_a_readable_secret(tmp_path):
    ping, hits = _counting_server()
    try:
        r = run(_dm_cfg(tmp_path, f"http://127.0.0.1:{ping.server_port}/x", mode=0o644), tmp_path / "sent", 1000)
        assert hits == [] and "mode 600" in r.stdout
    finally:
        ping.shutdown()


def test_deadman_refuses_plain_http_off_the_machine(tmp_path):
    r = run(_dm_cfg(tmp_path, "http://192.0.2.1/secret-uuid"), tmp_path / "sent", 1000)
    assert "must be https" in r.stdout and "secret-uuid" not in r.stdout


def test_deadman_never_prints_the_ping_url(tmp_path):
    for url in (f"http://127.0.0.1:{_free_port()}/secret-uuid",):   # nothing listening
        r = run(_dm_cfg(tmp_path, url), tmp_path / "sent", 1000)
        assert "deadman" in r.stdout and "secret-uuid" not in r.stdout + r.stderr
    bad, _ = _counting_server(500)
    try:
        r = run(_dm_cfg(tmp_path, f"http://127.0.0.1:{bad.server_port}/secret-uuid"), tmp_path / "sent", 1000)
        assert "500" in r.stdout and "secret-uuid" not in r.stdout + r.stderr
    finally:
        bad.shutdown()


def test_no_deadman_section_changes_nothing(tmp_path):
    cfg = _cfg(tmp_path, f"tcp://127.0.0.1:{_free_port()}")
    assert hb.deadman(hb._load_config(cfg)) == "off"
