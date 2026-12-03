import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from features.suggestion_box.retriever import Retriever, LoomUnavailable


def make_server(payload, status=200):
    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            n = int(self.headers.get("Content-Length", 0))
            self.rfile.read(n)
            body = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


def make_raw_server(body, status=200):
    """Server that sends raw bytes instead of JSON-encoded payload."""
    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            n = int(self.headers.get("Content-Length", 0))
            self.rfile.read(n)
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


def test_search_parses_loom_results():
    srv, url = make_server({"results": [
        {"path": "Projects/x.md", "heading": "H", "line_start": 3,
         "score": 10.36, "snippet": "s"}]})
    try:
        rows = Retriever(url).search("cockpit")
        assert rows[0]["path"] == "Projects/x.md"
        assert rows[0]["score"] == 10.36
    finally:
        srv.shutdown()
        srv.server_close()


def test_empty_results_are_reported_as_unhealthy():
    """Spec §8: empty must never render as calm. Loom returned [] for six weeks
    while index_status reported healthy — an empty list is indistinguishable
    from a dead index, so the caller must be forced to decide."""
    srv, url = make_server({"results": []})
    try:
        assert Retriever(url).search("anything") == []
        assert Retriever(url).health() is False
    finally:
        srv.shutdown()
        srv.server_close()


def test_unreachable_loom_raises_loom_unavailable():
    with pytest.raises(LoomUnavailable):
        Retriever("http://127.0.0.1:9").search("x")


def test_health_uses_a_real_query_not_a_status_endpoint():
    srv, url = make_server({"results": [{"path": "a.md", "heading": "",
                                         "line_start": 1, "score": 1.0,
                                         "snippet": ""}]})
    try:
        assert Retriever(url).health() is True
    finally:
        srv.shutdown()
        srv.server_close()


def test_http_error_becomes_loom_unavailable():
    """Non-200 status codes (e.g., 500, 503) must raise LoomUnavailable."""
    srv, url = make_server({}, status=500)
    try:
        with pytest.raises(LoomUnavailable):
            Retriever(url).search("anything")
    finally:
        srv.shutdown()
        srv.server_close()


def test_malformed_json_becomes_loom_unavailable():
    """Server sends 200 but body is not valid JSON (e.g., HTML)."""
    srv, url = make_raw_server(b"<html>not json</html>", status=200)
    try:
        with pytest.raises(LoomUnavailable):
            Retriever(url).search("anything")
    finally:
        srv.shutdown()
        srv.server_close()
