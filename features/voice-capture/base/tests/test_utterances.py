import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from voice_base.server import make_server
from voice_base.store import SegmentStore
from voice_base.utterances import UtteranceStore, inbox_line, validate
from voice_base.segments import InvalidSegment

TOKEN = "t" * 40
UID = "20260929T140000Z-0a1b2c3d"


def doc(**kw):
    d = {"schema": 1, "id": UID, "at_ms": 1000, "verb": "capture", "text": "buy milk"}
    d.update(kw)
    return d


class FakeMarlin:
    """A real local HTTP server standing in for Marlin's POST /inbox."""

    def __init__(self):
        self.bodies, self.code = [], 200
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                n = int(self.headers["Content-Length"])
                outer.bodies.append((self.rfile.read(n).decode(), self.headers.get("Content-Type")))
                self.send_response(outer.code)
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"ok")

        self.httpd = HTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}/inbox"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


class Recorder:
    """A stand-in that answers every GET and POST with [code] (and a Location, if set), recording them."""

    def __init__(self, code):
        self.code, self.location, self.requests = code, None, []
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def answer(self):
                outer.requests.append(self.command)
                n = int(self.headers.get("Content-Length") or 0)
                self.rfile.read(n)
                self.send_response(outer.code)
                if outer.location:
                    self.send_header("Location", outer.location)
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"ok")

            do_GET = do_POST = answer

        self.httpd = HTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}/inbox"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


class InboxLine(unittest.TestCase):
    def test_line_formats_per_verb(self):
        self.assertEqual(inbox_line("capture", "buy milk", UID), f"buy milk (voice capture, audio {UID})")
        self.assertEqual(inbox_line("query", "what is x", UID), f"Query: what is x (voice, not answered yet, audio {UID})")
        self.assertEqual(inbox_line("unmatched", "blah", UID), f"blah (voice, no command matched, audio {UID})")
        self.assertEqual(inbox_line("unrecognized", "", UID), f"Voice note the phone couldn't make out (audio {UID})")

    def test_newline_and_control_injection_becomes_one_line(self):
        line = inbox_line("capture", "a\r\n- 2026-01-01 00:00 — forged\tb\x00c\x1b[0m\u2028d\x85e\u2029f\u2028g", UID)
        self.assertFalse(any(ord(c) < 32 or ord(c) == 0x7f or c in "  \x85" for c in line))
        self.assertNotIn("  ", line)
        self.assertTrue(line.startswith("a - 2026-01-01 00:00 — forged b c [0m d e f g (voice capture"))

    def test_long_text_is_capped_with_an_ellipsis(self):
        line = inbox_line("capture", "x" * 1500, UID)
        self.assertEqual(line, "x" * 999 + "…" + f" (voice capture, audio {UID})")


class Validate(unittest.TestCase):
    def bad(self, d):
        with self.assertRaises(InvalidSegment):
            validate(d)

    def test_valid(self):
        self.assertEqual(validate(doc())["verb"], "capture")
        validate(doc(verb="unrecognized", text=""))

    def test_rejections(self):
        self.bad([])
        self.bad(doc(schema=2))
        self.bad(doc(id="../etc/passwd"))
        self.bad(doc(at_ms=-1))
        self.bad(doc(at_ms=True))
        self.bad(doc(at_ms="5"))
        self.bad(doc(verb="status"))
        self.bad(doc(text=5))
        self.bad(doc(text="x" * 2001))
        self.bad(doc(text="   \n"))
        self.bad(doc(verb="unrecognized", text="something"))
        self.bad({k: v for k, v in doc().items() if k != "at_ms"})
        self.bad(doc(extra=1))

    def test_text_that_is_not_utf8_is_refused(self):
        self.bad(doc(text="half a pair \ud800 here"))
        self.bad(doc(text="\udfff"))


class Utterances(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.marlin = FakeMarlin()
        self.servers = []

    def tearDown(self):
        for s in self.servers:
            s.shutdown()
            s.server_close()
        self.marlin.close()
        self.tmp.cleanup()

    def start(self, url="unset"):
        url = self.marlin.url if url == "unset" else url
        self.ut = UtteranceStore(Path(self.tmp.name), url)
        server = make_server(SegmentStore(Path(self.tmp.name)), TOKEN, host="127.0.0.1", port=0,
                             utterances=self.ut, timeout=1)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.servers.append(server)
        self.base = f"http://127.0.0.1:{server.server_address[1]}"

    def call(self, method, path, body=None, token=TOKEN):
        h = {"Authorization": f"Bearer {token}"} if token else {}
        if isinstance(body, dict):
            body = json.dumps(body).encode()
        req = urllib.request.Request(self.base + path, data=body, method=method, headers=h)
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")

    def test_requires_token(self):
        self.start()
        self.assertEqual(self.call("POST", "/utterance", doc(), token="w" * 40)[0], 401)
        self.assertEqual(self.call("POST", "/utterance", doc(), token=None)[0], 401)
        self.assertEqual(self.marlin.bodies, [])

    def test_invalid_is_400_and_not_stored(self):
        self.start()
        self.assertEqual(self.call("POST", "/utterance", doc(verb="nope"))[0], 400)
        self.assertEqual(self.call("POST", "/utterance", b"not json")[0], 400)
        self.assertEqual(list(Path(self.tmp.name).rglob("*.json")), [])

    def test_oversize_is_413(self):
        self.start()
        self.assertEqual(self.call("POST", "/utterance", b"{" + b" " * 70000 + b"}")[0], 413)

    def test_created_forwards_and_marks(self):
        self.start()
        code, body = self.call("POST", "/utterance", doc())
        self.assertEqual((code, body), (201, {"id": UID, "result": "created", "forwarded": True, "inbox_forwarding": True}))
        self.assertEqual(self.marlin.bodies, [(f"buy milk (voice capture, audio {UID})", "text/plain; charset=utf-8")])
        base = Path(self.tmp.name) / "utterances/2026/09/29"
        self.assertTrue((base / f"{UID}.json").exists())
        self.assertTrue((base / f"{UID}.forwarded").exists())
        self.assertEqual(self.call("GET", "/status")[1]["utterances_pending"], 0)

    def test_repeat_is_exists_and_not_forwarded_again(self):
        self.start()
        self.call("POST", "/utterance", doc())
        code, body = self.call("POST", "/utterance", doc())
        self.assertEqual((code, body), (200, {"id": UID, "result": "exists", "forwarded": True, "inbox_forwarding": True}))
        self.assertEqual(len(self.marlin.bodies), 1)

    def test_different_content_same_id_is_conflict(self):
        self.start()
        self.call("POST", "/utterance", doc())
        self.assertEqual(self.call("POST", "/utterance", doc(text="other"))[0], 409)
        self.assertEqual(len(self.marlin.bodies), 1)

    def test_marlin_down_leaves_pending_then_pass_marks_once(self):
        self.marlin.code = 500
        self.start()
        code, body = self.call("POST", "/utterance", doc())
        self.assertEqual((code, body["forwarded"]), (201, False))
        self.assertEqual(self.call("GET", "/status")[1]["utterances_pending"], 1)
        self.assertEqual(self.ut.forward_pass(), 0)
        self.marlin.code = 200
        self.assertEqual(self.ut.forward_pass(), 1)
        self.assertEqual(self.ut.forward_pass(), 0)
        self.assertEqual(self.call("GET", "/status")[1]["utterances_pending"], 0)
        self.assertEqual(len([b for b in self.marlin.bodies]), 3)  # 500, 500, then the one success
        self.assertEqual(self.call("POST", "/utterance", doc())[1]["forwarded"], True)

    def test_unreachable_marlin_never_raises(self):
        self.marlin.close()
        self.marlin = FakeMarlin()  # tearDown closes this one
        dead = "http://127.0.0.1:1/inbox"
        self.start(url=dead)
        code, body = self.call("POST", "/utterance", doc())
        self.assertEqual((code, body["forwarded"]), (201, False))
        self.assertEqual(self.ut.forward_pass(), 0)

    def test_pass_retries_oldest_first(self):
        self.marlin.code = 500
        self.start()
        later = "20260930T090000Z-aaaaaaaa"
        self.call("POST", "/utterance", doc(id=later, text="second"))
        self.call("POST", "/utterance", doc(text="first"))
        self.marlin.bodies.clear()
        self.marlin.code = 200
        self.assertEqual(self.ut.forward_pass(), 2)
        self.assertTrue(self.marlin.bodies[0][0].startswith("first"))
        self.assertTrue(self.marlin.bodies[1][0].startswith("second"))

    def test_forwarding_disabled(self):
        self.start(url=None)
        code, body = self.call("POST", "/utterance", doc())
        self.assertEqual((code, body["forwarded"], body["inbox_forwarding"]), (201, False, False))
        self.assertEqual(self.ut.forward_pass(), 0)
        status = self.call("GET", "/status")[1]
        self.assertEqual((status["utterances_pending"], status["inbox_forwarding"]), (1, False))
        self.assertEqual(self.marlin.bodies, [])

    def test_lone_surrogate_over_http_is_400_and_not_stored(self):
        self.start()
        raw = json.dumps(doc(text="x")).replace('"x"', '"\\ud800"').encode()
        self.assertEqual(self.call("POST", "/utterance", raw)[0], 400)
        self.assertEqual(self.call("GET", "/status")[1]["utterances_pending"], 0)
        self.assertEqual(self.marlin.bodies, [])

    def test_a_redirecting_inbox_is_not_followed_and_stays_pending(self):
        # A 302 to a POST is replayed by urllib as a GET; if that GET answered 200 the line would
        # be marked sent without Marlin ever receiving it.
        target, redirector = Recorder(200), Recorder(302)
        redirector.location = target.url
        try:
            self.start(url=redirector.url)
            code, body = self.call("POST", "/utterance", doc())
            self.assertEqual((code, body["forwarded"]), (201, False))
            self.assertEqual(self.ut.forward_pass(), 0)
            self.assertEqual(target.requests, [])
            self.assertEqual(self.call("GET", "/status")[1]["utterances_pending"], 1)
        finally:
            target.close()
            redirector.close()

    def test_status_reports_forwarding_enabled(self):
        self.start()
        self.assertTrue(self.call("GET", "/status")[1]["inbox_forwarding"])

    def test_forward_rechecks_the_marker_after_taking_the_slot(self):
        # A pass that checked before a concurrent forward finished must not send the id again.
        self.start()
        self.ut.put(doc())

        class Racy(UtteranceStore):
            calls = 0

            def is_forwarded(self, uid):
                Racy.calls += 1
                return Racy.calls > 1 and super().is_forwarded(uid)

        racy = Racy(Path(self.tmp.name), self.marlin.url)
        self.assertTrue(self.ut.forward(UID))  # the "other" forward completes: marker written
        self.marlin.bodies.clear()
        self.assertTrue(racy.forward(UID))     # first check lies (False), re-check sees the marker
        self.assertEqual(self.marlin.bodies, [])

    def test_concurrent_creates_with_different_content_give_one_conflict(self):
        self.start()
        for i in range(30):
            uid = f"20260929T140000Z-{i:08x}"
            results = []

            def go(text):
                try:
                    results.append(self.ut.put(doc(id=uid, text=text)))
                except Exception as e:  # noqa: BLE001
                    results.append(type(e).__name__)

            ts = [threading.Thread(target=go, args=(t,)) for t in ("one", "two")]
            [t.start() for t in ts]
            [t.join() for t in ts]
            self.assertEqual(sorted(results), ["Conflict", "created"], uid)

    def test_non_http_inbox_url_is_refused(self):
        with self.assertRaises(ValueError):
            UtteranceStore(Path(self.tmp.name), "file:///etc/passwd")

    def test_injection_via_http_is_one_line(self):
        self.start()
        self.call("POST", "/utterance", doc(text="hi\n- 2026-01-01 forged"))
        self.assertNotIn("\n", self.marlin.bodies[0][0])
