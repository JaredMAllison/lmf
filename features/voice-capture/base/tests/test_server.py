import hashlib
import json
import socket
import time
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from voice_base.server import make_server
from voice_base.store import SegmentStore
from voice_base.worker import WorkerStatus
from tests.helpers import SID, meta_for, opus_bytes

TOKEN = "t" * 40


class Server(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.clock = [1_000_000]
        self.status = WorkerStatus()
        self.server = make_server(SegmentStore(Path(self.tmp.name)), TOKEN, host="127.0.0.1", port=0,
                                  clock=lambda: self.clock[0], status=self.status, timeout=1)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def call(self, method, path, body=None, headers=None, token=TOKEN):
        h = dict(headers or {})
        if token:
            h["Authorization"] = f"Bearer {token}"
        req = urllib.request.Request(self.base + path, data=body, method=method, headers=h)
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")

    def test_health_needs_no_token(self):
        # The phone's home probe (FR-009): GET /health -> {"status": "ok"} (constitution).
        self.assertEqual(self.call("GET", "/health", token=None), (200, {"status": "ok"}))

    def test_everything_else_needs_the_token(self):
        for method, path in [("GET", f"/segments/{SID}"), ("PUT", f"/segments/{SID}/meta"), ("POST", "/liveness"), ("GET", "/liveness/gaps")]:
            self.assertEqual(self.call(method, path, body=b"{}" if method != "GET" else None, token="wrong" * 8)[0], 401, path)

    def test_upload_then_receipt(self):
        # FR-006: the phone deletes only after "received": true.
        audio = opus_bytes()
        code, _ = self.call("PUT", f"/segments/{SID}/audio", audio, {"X-Sha256": hashlib.sha256(audio).hexdigest()})
        self.assertEqual(code, 201)
        self.assertEqual(self.call("GET", f"/segments/{SID}"), (200, {"id": SID, "received": False}))
        code, _ = self.call("PUT", f"/segments/{SID}/meta", json.dumps(meta_for(audio)).encode())
        self.assertEqual(code, 201)
        self.assertEqual(self.call("GET", f"/segments/{SID}"), (200, {"id": SID, "received": True}))
        # A resend after a lost reply is harmless.
        self.assertEqual(self.call("PUT", f"/segments/{SID}/audio", audio, {"X-Sha256": hashlib.sha256(audio).hexdigest()})[0], 200)

    def test_bad_input_gets_a_clear_refusal(self):
        self.assertEqual(self.call("PUT", "/segments/..%2F..%2Fetc/audio", b"x", {"X-Sha256": "0" * 64})[0], 400)
        self.assertEqual(self.call("PUT", f"/segments/{SID}/audio", b"x", {"X-Sha256": "0" * 64})[0], 400)
        self.assertEqual(self.call("PUT", f"/segments/{SID}/meta", b"not json")[0], 400)

    def test_oversized_upload_is_refused_before_reading(self):
        req = urllib.request.Request(self.base + f"/segments/{SID}/audio", method="PUT",
                                     headers={"Authorization": f"Bearer {TOKEN}", "Content-Length": str(10**9), "X-Sha256": "0" * 64})
        with self.assertRaises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(req)
        self.assertEqual(e.exception.code, 413)

    def test_liveness_is_recorded_on_the_base_clock_and_lapses_show(self):
        # FR-013, SC-005.
        self.clock[0] = 1_000_000
        self.assertEqual(self.call("POST", "/liveness", json.dumps({"agent": "a16", "mode": "passive"}).encode())[0], 200)
        self.clock[0] = 1_100_000
        code, body = self.call("GET", "/liveness/gaps?since_ms=1000000&threshold_ms=300000")
        self.assertEqual((code, body["gaps"], body["lapsed"]), (200, [], False))
        self.clock[0] = 2_000_000
        code, body = self.call("GET", "/liveness/gaps?since_ms=1000000&threshold_ms=300000")
        self.assertEqual(body["gaps"], [[1_000_000, 2_000_000]])
        self.assertTrue(body["lapsed"])

    def test_liveness_rejects_junk(self):
        self.assertEqual(self.call("POST", "/liveness", b'{"agent": "", "mode": "passive"}')[0], 400)
        self.assertEqual(self.call("POST", "/liveness", b'{"agent": "a16", "mode": "loud"}')[0], 400)

    def test_a_short_token_refuses_to_start(self):
        with self.assertRaises(ValueError):
            make_server(SegmentStore(Path(self.tmp.name)), "short", host="127.0.0.1", port=0)

    def test_status_shows_a_stalled_worker_but_health_stays_ok(self):
        # /health is the phone's home probe, so a worker fault must not fail it; /status tells the truth.
        self.status.last_error = "PermissionError: disk full"
        self.assertEqual(self.call("GET", "/health", token=None), (200, {"status": "ok"}))
        code, body = self.call("GET", "/status")
        self.assertEqual((code, body["worker"]["last_error"], body["worker"]["last_ok_ms"]), (200, "PermissionError: disk full", None))
        self.assertEqual(self.call("GET", "/status", token=None)[0], 401)

    def test_a_stalled_upload_is_dropped_and_leaves_no_temp_file(self):
        # Review finding: a phone that walks out of range never closes the socket.
        sock = socket.create_connection(("127.0.0.1", self.server.server_address[1]))
        sock.sendall((f"PUT /segments/{SID}/audio HTTP/1.1\r\nHost: x\r\nAuthorization: Bearer {TOKEN}\r\n"
                      f"X-Sha256: {'0' * 64}\r\nContent-Length: 1000\r\n\r\nabc").encode())
        sock.settimeout(5)
        started = time.monotonic()
        try:
            while sock.recv(4096):
                pass
        except (ConnectionResetError, socket.timeout):
            pass
        finally:
            sock.close()
        self.assertLess(time.monotonic() - started, 4)
        time.sleep(0.2)
        leftovers = list(Path(self.tmp.name).rglob(".tmp-*"))
        self.assertEqual(leftovers, [])
