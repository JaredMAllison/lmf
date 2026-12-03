"""Loom HTTP client. The ONLY module that knows Loom exists.

HARD CONSTRAINT (spec §7.1): never open the Loom index directly. Two processes
holding Tantivy writers on one directory destroy it with no error on either
side. All access is HTTP.
"""
from __future__ import annotations

import http.client
import json
import urllib.error
import urllib.request

# A query guaranteed to match a healthy vault index. Used only by health().
_HEALTH_QUERY = "the"


class LoomUnavailable(Exception):
    """Loom could not be reached. Distinct from 'reached and returned nothing' —
    the caller must be able to tell those apart (spec §8)."""


class Retriever:
    def __init__(self, loom_url: str, timeout: float = 10.0):
        self.loom_url = loom_url.rstrip("/")
        self.timeout = timeout

    def search(self, query: str, limit: int = 20) -> list[dict]:
        if not query.strip():
            return []
        body = json.dumps({"query": query, "limit": limit}).encode("utf-8")
        req = urllib.request.Request(
            f"{self.loom_url}/api/search",
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
        except (urllib.error.URLError, OSError, json.JSONDecodeError,
                http.client.HTTPException, UnicodeDecodeError) as exc:
            raise LoomUnavailable(str(exc)) from exc
        return payload.get("results", [])

    def health(self, probe: str = _HEALTH_QUERY) -> bool:
        """Run a REAL query and assert non-empty.

        Deliberately does not call any status endpoint: during the 2026-08-01
        outage index_status reported 7744 healthy vectors while every search
        returned []. A status check would have passed throughout.
        """
        try:
            return len(self.search(probe, limit=1)) > 0
        except LoomUnavailable:
            return False
