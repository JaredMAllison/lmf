"""Wiring plus the SSE transport.

Uses http.server.ThreadingHTTPServer to match the existing webhook.py pattern
and to avoid introducing a web framework dependency.
"""
from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .composer import Composer
from .config import Config
from .display import DisplayState
from .ledger import TouchLedger
from .models import TurnEvent
from .retriever import LoomUnavailable, Retriever
from .window import Window, strip_paths

PANEL = Path(__file__).with_name("panel.html")


class Engine:
    def __init__(self, cfg, retriever, ledger):
        self.cfg = cfg
        self.retriever = retriever
        self.ledger = ledger
        self.window = Window(cfg)
        self.display = DisplayState(cfg)
        self.composer = Composer(cfg)
        self._status = "ok"
        self._stale: set[str] = set()
        # Guards self._status, self._stale, window, display: ThreadingHTTPServer
        # gives each /events connection its own thread polling census() every
        # 2s, and (from Task 11) POST /api/turn calls ingest() from a request
        # thread too. Coarse-grained on purpose — contention is trivial at
        # this scale (one turn every few seconds, one SSE poll every 2s).
        self._lock = threading.Lock()

    def mark_adapter_stale(self, name: str) -> None:
        """Called by an adapter that failed to parse its source. Spec §8: a
        broken adapter must be visible, or the feed silently watches one agent."""
        self._stale.add(name)

    def ingest(self, event) -> None:
        with self._lock:
            # Ledger first and unconditionally: audit must not depend on retrieval.
            self.ledger.record(event)
            self._stale.discard(event.agent)  # a parsed event proves the adapter works

            query = event.text if event.role == "user" else strip_paths(event.text)
            try:
                # Retriever.search runs under the lock, so a slow/hung Loom
                # briefly blocks census(). Acceptable at this scale — Retriever
                # already bounds it with a 10s timeout.
                results = self.retriever.search(query, limit=20)
                self._status = "ok" if results else "index_empty"
            except LoomUnavailable:
                self._status = "index_unavailable"
                results = []
            self.window.add(event, results)
            self.display.update(self.window.fused())

    def census(self) -> dict:
        with self._lock:
            stale = sorted(self._stale)
            if self._status != "ok":
                return {"status": self._status, "stale_adapters": stale, "categories": []}
            cats = self.composer.compose(self.display.ordered(), self.ledger)
            return {"status": "ok", "stale_adapters": stale, "categories": cats}


def serve(cfg: Config) -> None:
    engine = Engine(cfg, Retriever(cfg.loom_url), TouchLedger(cfg.ledger_path))

    class Handler(BaseHTTPRequestHandler):
        def _send(self, code, body: bytes, ctype: str):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path == "/":
                self._send(200, PANEL.read_bytes(), "text/html; charset=utf-8")
            elif self.path == "/api/census":
                self._send(200, json.dumps(engine.census()).encode(), "application/json")
            elif self.path == "/events":
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-cache")
                self.end_headers()
                try:
                    while True:
                        payload = json.dumps(engine.census())
                        self.wfile.write(f"data: {payload}\n\n".encode())
                        self.wfile.flush()
                        time.sleep(2)
                except (BrokenPipeError, ConnectionResetError):
                    return
            else:
                self._send(404, b"not found", "text/plain")

        def log_message(self, *a):
            pass

    # cfg.bind defaults to loopback; SB_BIND is the explicit opt-in for LAN.
    srv = ThreadingHTTPServer((cfg.bind, cfg.port), Handler)
    print(f"suggestion-box on http://{cfg.bind}:{cfg.port}")
    srv.serve_forever()


if __name__ == "__main__":
    serve(Config.from_env())
