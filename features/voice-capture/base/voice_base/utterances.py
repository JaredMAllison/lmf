"""Spoken commands that belong in the operator's inbox: stored durably, then forwarded to Marlin.

The phone posts one small JSON record per utterance. The base keeps it (the record outlives any
outage) and sends one line to Marlin's POST /inbox. Marlin is the inbox's single writer
(marlin-adr-056), so the base never touches Inbox.md. A line is only ever "sent" once: the
<id>.forwarded marker is written after Marlin answers 200, and a pass retries what has no marker.
"""
import json
import threading
import unicodedata
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

from .segments import InvalidSegment, check_id, day_dir
from .store import Conflict, _atomic_write

VERBS = {"capture", "query", "unmatched", "unrecognized"}
FIELDS = {"schema", "id", "at_ms", "verb", "text"}
MAX_TEXT = 2000
MAX_LINE_TEXT = 1000
FORWARD_TIMEOUT_S = 3


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Never follow a redirect: urllib replays a 302'd POST as a GET, and a 200 to that GET would
    mark the line sent though Marlin never received it. A 3xx raises and the line stays pending."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_opener = urllib.request.build_opener(_NoRedirect)


def _flatten(text: str) -> str:
    """One line, no control characters: the text becomes a line in a Markdown file, so a newline
    would let a spoken (or forged) record start a second, fake inbox entry."""
    out = "".join(
        " " if (unicodedata.category(c) in ("Cc", "Zl", "Zp") or c.isspace()) else c for c in text
    )
    return " ".join(out.split())


def inbox_line(verb: str, text: str, uid: str) -> str:
    """The exact line sent to Marlin, which adds its own timestamp prefix."""
    clean = _flatten(text)
    if len(clean) > MAX_LINE_TEXT:
        clean = clean[:MAX_LINE_TEXT - 1] + "…"
    if verb == "capture":
        return f"{clean} (voice capture, audio {uid})"
    if verb == "query":
        return f"Query: {clean} (voice, not answered yet, audio {uid})"
    if verb == "unmatched":
        return f"{clean} (voice, no command matched, audio {uid})"
    return f"Voice note the phone couldn't make out (audio {uid})"


def validate(d) -> dict:
    """Return the record if it meets the contract; otherwise raise InvalidSegment saying what."""
    if not isinstance(d, dict):
        raise InvalidSegment("utterance must be a JSON object")
    extra, missing = set(d) - FIELDS, FIELDS - set(d)
    if extra or missing:
        raise InvalidSegment(f"fields: unexpected {sorted(extra)}, missing {sorted(missing)}")
    if d["schema"] != 1 or type(d["schema"]) is not int:
        raise InvalidSegment("schema must be 1")
    check_id(d["id"])
    if type(d["at_ms"]) is not int or d["at_ms"] < 0:
        raise InvalidSegment("at_ms must be an integer >= 0")
    if d["verb"] not in VERBS:
        raise InvalidSegment(f"verb must be one of {sorted(VERBS)}")
    text = d["text"]
    if not isinstance(text, str) or len(text) > MAX_TEXT:
        raise InvalidSegment(f"text must be a string of at most {MAX_TEXT} characters")
    try:
        text.encode("utf-8")  # JSON can carry a lone surrogate ("\ud800"); it can't be stored or forwarded
    except UnicodeEncodeError:
        raise InvalidSegment("text must be valid Unicode (no lone surrogates)") from None
    if d["verb"] == "unrecognized":
        if text != "":
            raise InvalidSegment("text must be empty for unrecognized")
    elif not _flatten(text):
        raise InvalidSegment("text must not be empty")
    return d


class UtteranceStore:
    def __init__(self, root: Path, inbox_url=None):
        if inbox_url and urlparse(inbox_url).scheme not in ("http", "https"):
            raise ValueError("inbox URL must be http or https")
        self.root = Path(root) / "utterances"
        self.inbox_url = inbox_url or None
        self._inflight = set()
        self._lock = threading.Lock()
        self._put_lock = threading.Lock()  # one process: serialises exists-check + write per store

    @property
    def forwarding(self) -> bool:
        return self.inbox_url is not None

    def _path(self, uid: str) -> Path:
        return self.root / day_dir(uid) / f"{uid}.json"

    def _marker(self, uid: str) -> Path:
        return self._path(uid).with_suffix(".forwarded")

    def is_forwarded(self, uid: str) -> bool:
        return self._marker(uid).exists()

    def put(self, d: dict):
        """Store a validated record. Returns "created" or "exists"; Conflict if the id holds
        different content."""
        data = json.dumps(d, sort_keys=True, separators=(",", ":")).encode()
        path = self._path(d["id"])
        with self._put_lock:  # without it two first POSTs both pass exists() and the later wins
            if path.exists():
                if path.read_bytes() != data:
                    raise Conflict(f"utterance {d['id']} already stored with different content")
                return "exists"
            _atomic_write(path, data)
            return "created"

    def forward(self, uid: str) -> bool:
        """Try once to send this utterance's line. True if Marlin took it (marker written).
        Never raises: any failure just leaves the utterance pending."""
        try:
            if not self.forwarding or self.is_forwarded(uid):
                return self.is_forwarded(uid)
            with self._lock:
                if uid in self._inflight:
                    return False
                self._inflight.add(uid)
            try:
                if self.is_forwarded(uid):  # a concurrent forward may have finished since the first check
                    return True
                d = json.loads(self._path(uid).read_bytes())
                line = inbox_line(d["verb"], d["text"], uid).encode("utf-8")
                req = urllib.request.Request(
                    self.inbox_url, data=line, method="POST",
                    headers={"Content-Type": "text/plain; charset=utf-8"})
                with _opener.open(req, timeout=FORWARD_TIMEOUT_S) as r:
                    if r.status != 200:  # Marlin's /inbox answers 200 (contract); anything else is retried
                        return False
                _atomic_write(self._marker(uid), b"")
                return True
            finally:
                with self._lock:
                    self._inflight.discard(uid)
        except Exception:  # noqa: BLE001 - a forwarder must outlive any single failure; no detail logged
            return False

    def pending(self) -> list:
        """Ids with no marker, oldest first (ids sort by time, and so do the date folders)."""
        try:
            return [p.stem for p in sorted(self.root.rglob("*.json"))
                    if not p.with_suffix(".forwarded").exists()]
        except OSError:
            return []

    def forward_pass(self) -> int:
        """Retry every pending utterance. Returns how many were taken. Never raises."""
        if not self.forwarding:
            return 0
        return sum(1 for uid in self.pending() if self.forward(uid))
