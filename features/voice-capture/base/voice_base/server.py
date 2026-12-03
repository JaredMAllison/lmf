"""The base's HTTP surface. Standard library only, like Marlin's webhook.

    GET  /health                   {"status": "ok"}; unauthenticated, the phone's home probe
    PUT  /segments/<id>/audio      body = Opus bytes, header X-Sha256
    PUT  /segments/<id>/meta       body = segment metadata JSON
    GET  /segments/<id>            {"id", "received"}; the receipt the phone deletes on (FR-006)
    POST /liveness                 {"agent", "mode"}; recorded with the base's own clock
    GET  /liveness/gaps?since_ms=&threshold_ms=   gaps up to now, including a current lapse
    POST /utterance                a spoken inbox command; stored, then forwarded to Marlin's /inbox
    GET  /status                   the transcription worker's last good pass and last error, and
                                   the inbox forwarder's backlog

Everything except /health needs "Authorization: Bearer <token>". The LAN is reachable over
WireGuard from anywhere (wearable-adr-010), so network position is not authentication.
"""
import hmac
import json
import re
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from .liveness import gaps
from .segments import InvalidSegment
from .utterances import validate as validate_utterance
from .store import Conflict

MAX_AUDIO_BYTES = 64 * 1024 * 1024  # a 1-hour segment at 24 kbps is about 11 MB
MAX_JSON_BYTES = 64 * 1024
SEGMENT_ROUTE = re.compile(r"^/segments/([^/]+)(?:/(audio|meta))?$")


def now_ms() -> int:
    return int(time.time() * 1000)


def make_handler(store, token: str, clock=now_ms, status=None, timeout: float = 60, utterances=None):
    expected = f"Bearer {token}".encode()
    handler_timeout = timeout

    class Handler(BaseHTTPRequestHandler):
        server_version = "voice-base"
        # A phone that walks out of range mid-upload never closes its socket. Without a timeout
        # the read blocks forever, holding a thread and a partial temp file.
        timeout = handler_timeout

        def log_message(self, fmt, *args):  # no request bodies or tokens in logs
            pass

        def _send(self, code: int, body: dict):
            data = json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _authorized(self) -> bool:
            got = (self.headers.get("Authorization") or "").encode()
            if hmac.compare_digest(got, expected):
                return True
            self._send(401, {"error": "unauthorized"})
            return False

        def _length(self, limit: int):
            raw = self.headers.get("Content-Length")
            if raw is None or not raw.isdigit():
                self._send(411, {"error": "Content-Length required"})
                return None
            n = int(raw)
            if n > limit:
                self._send(413, {"error": f"body over {limit} bytes"})
                return None
            return n

        def do_GET(self):
            url = urlparse(self.path)
            if url.path == "/health":
                return self._send(200, {"status": "ok"})
            if not self._authorized():
                return
            m = SEGMENT_ROUTE.match(url.path)
            if m and m.group(2) is None:
                try:
                    return self._send(200, {"id": m.group(1), "received": store.received(m.group(1))})
                except InvalidSegment as e:
                    return self._send(400, {"error": str(e)})
            if url.path == "/status":
                worker = {"last_ok_ms": status.last_ok_ms, "last_error": status.last_error} if status else None
                body = {"worker": worker}
                if utterances:
                    body["utterances_pending"] = len(utterances.pending())
                    body["inbox_forwarding"] = utterances.forwarding
                return self._send(200, body)
            if url.path == "/liveness/gaps":
                q = parse_qs(url.query)
                try:
                    since = int(q.get("since_ms", ["0"])[0])
                    threshold = int(q.get("threshold_ms", ["300000"])[0])
                except ValueError:
                    return self._send(400, {"error": "since_ms and threshold_ms must be integers"})
                now = clock()
                found = gaps(store.liveness_times(), since, now, threshold)
                return self._send(200, {"now_ms": now, "gaps": found, "lapsed": bool(found) and found[-1][1] == now})
            self._send(404, {"error": "not found"})

        def do_PUT(self):
            if not self._authorized():
                return
            m = SEGMENT_ROUTE.match(urlparse(self.path).path)
            if not m or m.group(2) is None:
                return self._send(404, {"error": "not found"})
            sid, part = m.group(1), m.group(2)
            try:
                if part == "audio":
                    n = self._length(MAX_AUDIO_BYTES)
                    if n is None:
                        return
                    sha = (self.headers.get("X-Sha256") or "").lower()
                    result = store.put_audio(sid, self.rfile, n, sha)
                else:
                    n = self._length(MAX_JSON_BYTES)
                    if n is None:
                        return
                    result = store.put_meta(sid, self.rfile.read(n))
            except InvalidSegment as e:
                return self._send(400, {"error": str(e)})
            except Conflict as e:
                return self._send(409, {"error": str(e)})
            self._send(201 if result == "created" else 200, {"id": sid, "result": result})

        def do_POST(self):
            if not self._authorized():
                return
            path = urlparse(self.path).path
            if path not in ("/liveness", "/utterance") or (path == "/utterance" and not utterances):
                return self._send(404, {"error": "not found"})
            n = self._length(MAX_JSON_BYTES)
            if n is None:
                return
            if path == "/utterance":
                return self._utterance(self.rfile.read(n))
            try:
                doc = json.loads(self.rfile.read(n))
                agent, mode = doc["agent"], doc["mode"]
                if not (isinstance(agent, str) and 0 < len(agent) <= 64 and mode in {"off", "passive", "active"}):
                    raise ValueError
            except (ValueError, KeyError, TypeError):
                return self._send(400, {"error": 'expected {"agent": str, "mode": "off|passive|active"}'})
            store.record_liveness(clock(), agent, mode)
            self._send(200, {"recorded": True})

        def _utterance(self, raw: bytes):
            try:
                d = validate_utterance(json.loads(raw))
            except (ValueError, InvalidSegment) as e:  # JSONDecodeError is a ValueError
                msg = str(e) if isinstance(e, InvalidSegment) else "body must be JSON"
                return self._send(400, {"error": msg})
            try:
                result = utterances.put(d)
            except Conflict as e:
                return self._send(409, {"error": str(e)})
            # One synchronous try so the common case answers "forwarded": true; a failure here
            # is not the phone's problem, the forwarder pass retries.
            forwarded = utterances.forward(d["id"])
            # inbox_forwarding: whether this base forwards at all, so the phone can say "off" rather
            # than "when Marlin answers" for a line that will never be sent.
            self._send(201 if result == "created" else 200,
                       {"id": d["id"], "result": result, "forwarded": forwarded,
                        "inbox_forwarding": utterances.forwarding})

    return Handler


def make_server(store, token: str, host: str = "0.0.0.0", port: int = 7840, clock=now_ms, status=None,
                timeout: float = 60, utterances=None):
    if not token or len(token) < 32:
        raise ValueError("refusing to start: the token must be at least 32 characters")
    return ThreadingHTTPServer((host, port), make_handler(store, token, clock, status, timeout, utterances))
