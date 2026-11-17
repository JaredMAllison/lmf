"""HTTP layer: routing, input limits, and serialized writes.

Business rules live in model.py and disk access in store.py; this module only
translates HTTP to those two and back.
"""
from __future__ import annotations

import json
import re
import sys
import threading
import traceback
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from . import model
from .store import Store

MAX_BODY = 16 * 1024
STATIC_DIR = Path(__file__).resolve().parent / "static"
STATIC_NAME = re.compile(r"^[a-z0-9_-]+\.(html|js|css)$")
CONTENT_TYPES = {
    "html": "text/html; charset=utf-8",
    "js": "text/javascript; charset=utf-8",
    "css": "text/css; charset=utf-8",
}
SECURITY_HEADERS = {
    "Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'; base-uri 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}
NO_PROJECTS_PAGE = (
    b"<!doctype html><html><head><meta charset='utf-8'>"
    b"<meta name='viewport' content='width=device-width,initial-scale=1'>"
    b"<title>Community Project</title></head><body><p>No projects yet.</p></body></html>"
)


def now_iso() -> str:
    return datetime.now().strftime("%Y-%m-%dT%H:%M:%S")


class HttpError(Exception):
    def __init__(self, status: int, message: str, current: dict | None = None):
        super().__init__(message)
        self.status, self.message, self.current = status, message, current


class Handler(BaseHTTPRequestHandler):
    server_version = "CommunityProject/1"
    store: Store  # set on the subclass by make_server
    lock: threading.Lock
    timeout = 10  # seconds a client may stall mid-request before the socket is dropped

    # --- plumbing -----------------------------------------------------------

    def log_message(self, fmt, *args):  # keep the journal quiet; errors still go to stderr
        pass

    def _send(self, status: int, body: bytes, ctype: str, extra: dict | None = None):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in SECURITY_HEADERS.items():
            self.send_header(k, v)
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, status: int, obj, extra: dict | None = None):
        headers = {"Cache-Control": "no-store", **(extra or {})}
        self._send(status, json.dumps(obj, ensure_ascii=False).encode(), "application/json", headers)

    def _dispatch(self, routes):
        try:
            url = urlsplit(self.path)
            parts = [unquote(p) for p in url.path.split("/")[1:]]
            routes(parts, parse_qs(url.query))
        except HttpError as e:
            self._json(e.status, {"error": e.message, "current": e.current})
        except Exception:
            traceback.print_exc(file=sys.stderr)
            self._json(500, {"error": "internal error", "current": None})

    def _project_id(self, pid: str) -> str:
        if not self.store.valid_id(pid):
            raise HttpError(404, "no such project")
        return pid

    def _load(self, pid: str) -> dict:
        try:
            return self.store.load(self._project_id(pid))
        except KeyError:
            raise HttpError(404, "no such project") from None

    # --- GET ----------------------------------------------------------------

    def do_GET(self):
        self._dispatch(self._get)

    def _get(self, parts, query):
        if parts == [""]:
            return self._root()
        if len(parts) == 2 and parts[0] == "p":
            self._load(parts[1])
            return self._static("index.html")
        if len(parts) == 2 and parts[0] == "static":
            return self._static(parts[1])
        if parts == ["api", "projects"]:
            return self._json(200, self.store.list_projects())
        if len(parts) == 3 and parts[:2] == ["api", "projects"]:
            board = self._load(parts[2])
            since = query.get("since", [None])[0]
            if since is not None and since == str(board["version"]):
                return self._json(200, {"unchanged": True, "version": board["version"]})
            return self._json(200, model.view(board))
        if len(parts) == 4 and parts[:2] == ["api", "projects"] and parts[3] == "log":
            pid = self._load(parts[2])["id"]
            return self._json(200, list(reversed(self.store.read_log(pid))))
        raise HttpError(404, "not found")

    def _root(self):
        projects = self.store.list_projects()
        if not projects:
            return self._send(200, NO_PROJECTS_PAGE, CONTENT_TYPES["html"])
        now = now_iso()
        upcoming = sorted((p for p in projects if p["deadline"] >= now), key=lambda p: p["deadline"])
        target = upcoming[0] if upcoming else max(projects, key=lambda p: p["deadline"])
        self._send(302, b"", "text/plain", {"Location": f"/p/{target['id']}"})

    def _static(self, name: str):
        if not STATIC_NAME.fullmatch(name):
            raise HttpError(404, "not found")
        path = STATIC_DIR / name
        if not path.is_file():
            raise HttpError(404, "not found")
        self._send(200, path.read_bytes(), CONTENT_TYPES[name.rsplit(".", 1)[1]],
                   {"Cache-Control": "no-cache"})

    # --- POST ---------------------------------------------------------------

    def do_POST(self):
        self._dispatch(self._post)

    def _post(self, parts, query):
        if not (len(parts) == 4 and parts[:2] == ["api", "projects"] and parts[3] == "ops"):
            raise HttpError(404, "not found")
        pid = self._project_id(parts[2])
        body = self._read_body()
        who, op, args = body.get("who"), body.get("op"), body.get("args")
        if not isinstance(op, str):
            raise HttpError(400, "'op' must be a string")
        with self.lock:
            board = self._load(pid)
            try:
                entries = model.apply_op(board, who, op, args, now_iso())
            except model.OpError as e:
                raise HttpError(e.status, e.message, e.current) from None
            if entries:
                self.store.save(board)
                self.store.append_log(pid, entries)
        self._json(200, {"version": board["version"], "board": model.view(board)})

    def _read_body(self) -> dict:
        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError:
            raise HttpError(411, "Content-Length required") from None
        if length < 0:
            raise HttpError(400, "bad Content-Length")
        if length > MAX_BODY:
            self.close_connection = True
            raise HttpError(413, "request too large")
        try:
            body = json.loads(self.rfile.read(length))
        except (json.JSONDecodeError, UnicodeDecodeError, RecursionError):
            raise HttpError(400, "body must be JSON") from None
        except (TimeoutError, OSError):
            self.close_connection = True
            raise HttpError(408, "request body arrived too slowly") from None
        if not isinstance(body, dict):
            raise HttpError(400, "body must be a JSON object")
        return body


def make_server(store: Store, host: str, port: int, request_timeout: float = 10) -> ThreadingHTTPServer:
    handler = type("BoundHandler", (Handler,), {
        "store": store, "lock": threading.Lock(), "timeout": request_timeout,
    })
    server = ThreadingHTTPServer((host, port), handler)
    server.daemon_threads = True
    return server
