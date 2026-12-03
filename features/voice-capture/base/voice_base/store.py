"""Files on the base: audio, metadata, transcripts, errors and liveness, under one data root.

Audio stays outside the vault (FR-008, wearable-adr-002 §3). Every write is atomic: a temp file
in the same directory, fsync, then rename, so no reader ever sees a partial file.
"""
import hashlib
import json
import os
import tempfile
from pathlib import Path

from .segments import InvalidSegment, check_id, day_dir, parse_meta

CHUNK = 64 * 1024


class Conflict(Exception):
    """The segment already exists with different content. Nothing was changed."""


def _fsync_dir(directory) -> None:
    """Make renames and new entries in directory durable. A file fsync alone does not."""
    fd = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _makedirs_durable(directory: Path) -> None:
    """mkdir -p, syncing the parent of every level it creates, so a new day's folder survives
    power loss along with the file inside it."""
    missing = []
    d = directory
    while not d.exists():
        missing.append(d)
        d = d.parent
    for level in reversed(missing):
        level.mkdir(exist_ok=True)
        _fsync_dir(level.parent)


def _atomic_write(path: Path, data: bytes) -> None:
    _makedirs_durable(path.parent)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
        _fsync_dir(path.parent)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(CHUNK), b""):
            h.update(chunk)
    return h.hexdigest()


class SegmentStore:
    def __init__(self, root: Path):
        self.root = Path(root)

    def audio_path(self, sid: str) -> Path:
        return self.root / "audio" / day_dir(sid) / f"{sid}.opus"

    def meta_path(self, sid: str) -> Path:
        return self.root / "audio" / day_dir(sid) / f"{sid}.json"

    def transcript_path(self, sid: str) -> Path:
        return self.root / "transcripts" / day_dir(sid) / f"{sid}.md"

    def error_path(self, sid: str) -> Path:
        return self.root / "errors" / f"{sid}.json"

    def put_audio(self, sid: str, stream, length: int, sha256: str) -> str:
        """Store audio read from stream. Returns 'created' or 'same'. Raises Conflict or InvalidSegment."""
        check_id(sid)
        path = self.audio_path(sid)
        _makedirs_durable(path.parent)
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
        try:
            h, remaining = hashlib.sha256(), length
            with os.fdopen(fd, "wb") as f:
                while remaining > 0:
                    chunk = stream.read(min(CHUNK, remaining))
                    if not chunk:
                        raise InvalidSegment("upload ended early")
                    h.update(chunk)
                    f.write(chunk)
                    remaining -= len(chunk)
                f.flush()
                os.fsync(f.fileno())
            if h.hexdigest() != sha256:
                raise InvalidSegment("audio does not match its sha256")
            if path.exists():
                if _sha256_file(path) == sha256:
                    return "same"
                raise Conflict(f"{sid}: different audio already stored")
            os.replace(tmp, path)
            _fsync_dir(path.parent)  # the receipt depends on this rename surviving power loss
            return "created"
        finally:
            Path(tmp).unlink(missing_ok=True)

    def put_meta(self, sid: str, raw: bytes) -> str:
        """Validate and store metadata. Returns 'created' or 'same'. Raises Conflict or InvalidSegment."""
        try:
            doc = json.loads(raw)
        except (ValueError, UnicodeDecodeError) as e:
            raise InvalidSegment("metadata is not valid JSON") from e
        meta = parse_meta(doc)
        if meta.id != check_id(sid):
            raise InvalidSegment("metadata id does not match the URL")
        canonical = json.dumps(doc, sort_keys=True).encode()
        path = self.meta_path(sid)
        if path.exists():
            if path.read_bytes() == canonical:
                return "same"
            raise Conflict(f"{sid}: different metadata already stored")
        _atomic_write(path, canonical)
        return "created"

    def meta(self, sid: str):
        return parse_meta(json.loads(self.meta_path(sid).read_bytes()))

    def received(self, sid: str) -> bool:
        """True only when audio and metadata are both stored and the audio matches the metadata's
        hash. This is the receipt the phone waits for before deleting its copy (FR-006)."""
        a, m = self.audio_path(sid), self.meta_path(sid)
        return a.exists() and m.exists() and _sha256_file(a) == self.meta(sid).sha256

    def pending(self):
        """Received segments with no transcript and no recorded error, oldest recording first."""
        out = []
        for m in sorted((self.root / "audio").glob("*/*/*/*.json")):
            sid = m.stem
            if self.transcript_path(sid).exists() or self.error_path(sid).exists():
                continue
            if self.received(sid):
                out.append(self.meta(sid))
        return sorted(out, key=lambda meta: (meta.start_ms, meta.id))

    def write_transcript(self, sid: str, text: str) -> None:
        _atomic_write(self.transcript_path(sid), text.encode())

    def write_error(self, sid: str, message: str) -> None:
        _atomic_write(self.error_path(sid), json.dumps({"id": sid, "error": message}).encode())

    def sweep_temp(self) -> int:
        """Run at startup: remove temp files a crash left behind. Returns how many."""
        stray = list(self.root.rglob(".tmp-*"))
        for path in stray:
            path.unlink(missing_ok=True)
        return len(stray)

    def attempt_path(self, sid: str) -> Path:
        return self.root / "errors" / f"{sid}.attempt"

    def begin_attempt(self, sid: str) -> None:
        """Mark a segment as being transcribed. If the process dies before end_attempt, the next
        start turns the marker into an error record instead of crashing on it again."""
        _atomic_write(self.attempt_path(sid), b"")

    def end_attempt(self, sid: str) -> None:
        self.attempt_path(sid).unlink(missing_ok=True)

    def recover_attempts(self):
        """Run at startup: every leftover marker becomes an error record. Returns their ids."""
        found = []
        for marker in sorted((self.root / "errors").glob("*.attempt")):
            sid = marker.stem
            self.write_error(sid, "the process ended while transcribing this segment (crash or out of memory)")
            marker.unlink()
            found.append(sid)
        return found

    def record_liveness(self, received_ms: int, agent: str, mode: str) -> None:
        """Append one signal. If a crash left a torn last line, start a fresh line first, so the
        torn one can't swallow this one."""
        path = self.root / "liveness" / "liveness.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps({"received_ms": received_ms, "agent": agent, "mode": mode}) + "\n"
        with open(path, "a+b") as f:
            if f.tell() > 0:
                f.seek(-1, os.SEEK_END)
                if f.read(1) != b"\n":
                    line = "\n" + line
            f.write(line.encode())

    def liveness_times(self):
        """Every recorded receive time. Lines that don't parse (a torn write) are skipped."""
        path = self.root / "liveness" / "liveness.jsonl"
        if not path.exists():
            return []
        times = []
        for line in path.read_text(errors="replace").splitlines():
            try:
                t = json.loads(line)["received_ms"]
            except (ValueError, KeyError, TypeError):
                continue
            if type(t) is int:
                times.append(t)
        return times
