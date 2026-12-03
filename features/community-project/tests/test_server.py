"""Server tests over real HTTP (no mocks): a server on port 0 in a thread."""
import json
import subprocess
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from community_project.model import seed_board
from community_project.server import make_server
from community_project.store import Store

FEATURE_ROOT = Path(__file__).resolve().parent.parent
NOW = "2026-01-01T10:00"


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


@pytest.fixture
def srv(tmp_path):
    store = Store(tmp_path)
    store.create(seed_board({
        "id": "spring-clean", "title": "Spring clean", "deadline": "2999-01-03T09:00",
        "roster": ["alice", "bob"],
        "areas": [{"name": "Kitchen", "tasks": ["Wipe counters", "Mop floor"]}],
    }, NOW))
    server = make_server(store, "127.0.0.1", 0)
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    yield base, store
    server.shutdown()
    server.server_close()


def req(base, path, body=None, raw=None, method=None):
    data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
    r = urllib.request.Request(base + path, data=data, method=method,
                               headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(r) as resp:
            return resp.status, dict(resp.headers), resp.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read()


def op(base, who, name, args):
    return req(base, "/api/projects/spring-clean/ops", {"who": who, "op": name, "args": args})


def task_ids(base):
    _, _, body = req(base, "/api/projects/spring-clean")
    return [i["id"] for i in json.loads(body)["items"] if i["kind"] == "task"]


def test_get_board_and_since_unchanged(srv):
    base, _ = srv
    code, _, body = req(base, "/api/projects/spring-clean")
    b = json.loads(body)
    assert code == 200 and b["title"] == "Spring clean" and "area_status" in b
    code, _, body = req(base, f"/api/projects/spring-clean?since={b['version']}")
    assert code == 200 and json.loads(body) == {"unchanged": True, "version": b["version"]}


def test_post_op_roundtrip_and_log(srv):
    base, _ = srv
    tid = task_ids(base)[0]
    code, _, body = op(base, "alice", "claim", {"id": tid})
    assert code == 200
    out = json.loads(body)
    assert out["version"] == 1
    assert next(i for i in out["board"]["items"] if i["id"] == tid)["claimed_by"] == "alice"
    code, _, body = req(base, "/api/projects/spring-clean/log")
    log = json.loads(body)
    assert code == 200 and log[0]["action"] == "claim" and log[0]["who"] == "alice"


def test_log_newest_first(srv):
    base, _ = srv
    t1, t2 = task_ids(base)
    op(base, "alice", "claim", {"id": t1})
    op(base, "bob", "claim", {"id": t2})
    _, _, body = req(base, "/api/projects/spring-clean/log")
    assert [e["who"] for e in json.loads(body)] == ["bob", "alice"]


def test_blank_name_400(srv):
    base, store = srv
    code, _, body = op(base, "   ", "claim", {"id": task_ids(base)[0]})
    assert code == 400 and "error" in json.loads(body)
    assert store.load("spring-clean")["version"] == 0


def test_conflict_returns_current(srv):
    base, _ = srv
    tid = task_ids(base)[0]
    op(base, "alice", "claim", {"id": tid})
    code, _, body = op(base, "bob", "claim", {"id": tid})
    out = json.loads(body)
    assert code == 409 and out["current"]["claimed_by"] == "alice"


def _race(base, calls):
    barrier = threading.Barrier(len(calls))
    results = [None] * len(calls)

    def run(i, who, tid):
        barrier.wait()
        results[i] = op(base, who, "claim", {"id": tid})[0]

    threads = [threading.Thread(target=run, args=(i, *c)) for i, c in enumerate(calls)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return results


def test_concurrent_same_claim_one_409(srv):
    base, store = srv
    tid = task_ids(base)[0]
    codes = _race(base, [("alice", tid), ("bob", tid)])
    assert sorted(codes) == [200, 409]
    assert len(store.read_log("spring-clean")) == 1


def test_concurrent_different_claims_both_land(srv):
    base, store = srv
    t1, t2 = task_ids(base)
    assert _race(base, [("alice", t1), ("bob", t2)]) == [200, 200]
    b = store.load("spring-clean")
    claimed = {i["id"]: i["claimed_by"] for i in b["items"] if i["kind"] == "task"}
    assert claimed == {t1: "alice", t2: "bob"} and b["version"] == 2


def test_oversize_body_413(srv):
    base, _ = srv
    code, _, _ = req(base, "/api/projects/spring-clean/ops", raw=b"x" * (16 * 1024 + 1))
    assert code == 413


@pytest.mark.parametrize("raw", [
    b"{not json",
    b"[]",
    json.dumps({"who": "alice", "op": "claim", "args": "nope"}).encode(),
    json.dumps({"who": 7, "op": "claim", "args": {}}).encode(),
])
def test_bad_json_and_bad_args_400(srv, raw):
    base, _ = srv
    code, _, body = req(base, "/api/projects/spring-clean/ops", raw=raw)
    assert code == 400
    assert "Traceback" not in body.decode()


def test_bad_project_id_404(srv):
    base, _ = srv
    assert req(base, "/api/projects/..%2Fx")[0] == 404
    assert req(base, "/api/projects/missing")[0] == 404
    assert op(base, "alice", "claim", {"id": task_ids(base)[0]})[0] == 200  # sanity
    assert req(base, "/api/projects/missing/ops", {"who": "a", "op": "claim", "args": {}})[0] == 404


def test_static_traversal_404(srv):
    base, _ = srv
    assert req(base, "/static/..%2Fserver.py")[0] == 404
    assert req(base, "/static/../server.py")[0] == 404
    assert req(base, "/static/nope.js")[0] == 404


def test_page_served_for_project(srv):
    base, _ = srv
    code, headers, body = req(base, "/p/spring-clean")
    assert code == 200 and b"<html" in body.lower()
    assert req(base, "/p/missing")[0] == 404


def test_root_redirects_to_nearest(srv):
    base, store = srv
    store.create(seed_board({"id": "later", "title": "L", "deadline": "3000-01-01T00:00"}, NOW))
    store.create(seed_board({"id": "past", "title": "P", "deadline": "2000-01-01T00:00"}, NOW))
    opener = urllib.request.build_opener(NoRedirect)
    try:
        opener.open(base + "/")
        pytest.fail("expected a redirect")
    except urllib.error.HTTPError as e:
        assert e.code == 302 and e.headers["Location"] == "/p/spring-clean"


def test_root_without_projects(tmp_path):
    server = make_server(Store(tmp_path), "127.0.0.1", 0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        code, _, body = req(f"http://127.0.0.1:{server.server_address[1]}", "/")
        assert code == 200 and b"No projects yet" in body
    finally:
        server.shutdown()
        server.server_close()


def test_csp_header_present(srv):
    base, _ = srv
    for path in ("/p/spring-clean", "/api/projects"):
        _, headers, _ = req(base, path)
        assert headers["Content-Security-Policy"].startswith("default-src 'self'")
        assert headers["X-Content-Type-Options"] == "nosniff"


def test_cli_new_creates_project(tmp_path):
    seed = FEATURE_ROOT / "examples" / "seed.example.json"
    r = subprocess.run(
        [sys.executable, "-m", "community_project", "new", "--data", str(tmp_path), "--seed", str(seed)],
        cwd=FEATURE_ROOT, capture_output=True, text=True,
    )
    assert r.returncode == 0, r.stderr
    assert Store(tmp_path).load("spring-clean")["title"] == "Spring clean"
    r2 = subprocess.run(
        [sys.executable, "-m", "community_project", "new", "--data", str(tmp_path), "--seed", str(seed)],
        cwd=FEATURE_ROOT, capture_output=True, text=True,
    )
    assert r2.returncode != 0 and "exists" in r2.stderr


# --- final-review fixes ------------------------------------------------------

import socket
import time


def _raw(base, data, wait=3.0):
    host, port = base[len("http://"):].split(":")
    s = socket.create_connection((host, int(port)), timeout=wait)
    s.sendall(data)
    start = time.monotonic()
    try:
        resp = s.recv(4096)
    except socket.timeout:
        resp = b"TIMEOUT"
    s.close()
    return resp, time.monotonic() - start


def test_negative_content_length_400(srv):
    base, _ = srv
    resp, _ = _raw(base, b"POST /api/projects/spring-clean/ops HTTP/1.1\r\nHost: x\r\nContent-Length: -1\r\n\r\n")
    assert resp.startswith(b"HTTP/1.0 400")


def test_short_body_times_out_not_hangs(tmp_path):
    store = Store(tmp_path)
    store.create(seed_board({"id": "p", "title": "P", "deadline": "2999-01-01T00:00"}, NOW))
    server = make_server(store, "127.0.0.1", 0, request_timeout=0.5)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        resp, took = _raw(f"http://127.0.0.1:{server.server_address[1]}",
                          b"POST /api/projects/p/ops HTTP/1.1\r\nHost: x\r\nContent-Length: 100\r\n\r\n{\"who\"")
        assert resp != b"TIMEOUT" and took < 2.5
    finally:
        server.shutdown()
        server.server_close()


def test_deeply_nested_json_400(srv):
    base, _ = srv
    code, _, _ = req(base, "/api/projects/spring-clean/ops", raw=b"[" * 15000)
    assert code == 400
