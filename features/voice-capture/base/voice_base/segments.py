"""The segment contract between phone and base: ids, metadata, and where files live.

Pure functions only. The phone (plan 4) produces this; the base validates it before trusting it.
"""
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import PurePosixPath

# YYYYMMDDTHHMMSSZ-<8 hex>: sortable, date-shardable, and safe as a path component.
SEGMENT_ID = re.compile(r"(\d{4})(\d{2})(\d{2})T\d{6}Z-[0-9a-f]{8}")
SHA256 = re.compile(r"[0-9a-f]{64}")
# Always fullmatch: in Python, "$" also matches before a trailing newline.
MICS = {"open", "throat", "unknown"}
MODES = {"off", "passive", "active"}
FIELDS = {"schema", "id", "start_ms", "end_ms", "mic", "declared", "mode", "codec",
          "sample_rate", "bitrate", "media_playing", "sha256"}


class InvalidSegment(ValueError):
    """The phone sent something that does not meet the contract. The message says what."""


@dataclass(frozen=True)
class SegmentMeta:
    id: str
    start_ms: int
    end_ms: int
    mic: str
    declared: bool
    mode: str
    bitrate: int
    media_playing: tuple  # ((start_offset_ms, end_offset_ms), ...)
    sha256: str


def check_id(segment_id: str) -> str:
    """Return the id if valid. Anything else is refused before it can reach a path (traversal)."""
    if not isinstance(segment_id, str) or not SEGMENT_ID.fullmatch(segment_id):
        raise InvalidSegment(f"bad segment id: {segment_id!r}")
    return segment_id


def _int(d, key, minimum=0):
    v = d.get(key)
    if type(v) is not int or v < minimum:
        raise InvalidSegment(f"{key} must be an integer >= {minimum}")
    return v


def parse_meta(d: dict) -> SegmentMeta:
    """Validate a decoded metadata object. Unknown or missing fields are refused."""
    if not isinstance(d, dict):
        raise InvalidSegment("metadata must be a JSON object")
    extra, missing = set(d) - FIELDS, FIELDS - set(d)
    if extra or missing:
        raise InvalidSegment(f"fields: unexpected {sorted(extra)}, missing {sorted(missing)}")
    if d["schema"] != 1:
        raise InvalidSegment("schema must be 1")
    check_id(d["id"])
    start, end = _int(d, "start_ms"), _int(d, "end_ms")
    if end < start:
        raise InvalidSegment("end_ms before start_ms")
    stamp = datetime.fromtimestamp(start // 1000, tz=timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    if not d["id"].startswith(stamp):
        raise InvalidSegment(f"id must begin with the start time in UTC ({stamp})")
    if d["mic"] not in MICS:
        raise InvalidSegment(f"mic must be one of {sorted(MICS)}")
    if d["mode"] not in MODES:
        raise InvalidSegment(f"mode must be one of {sorted(MODES)}")
    if type(d["declared"]) is not bool:
        raise InvalidSegment("declared must be true or false")
    if d["codec"] != "opus" or d["sample_rate"] != 16000:
        raise InvalidSegment("audio must be opus at 16000 Hz (FR-023)")
    bitrate = _int(d, "bitrate", minimum=6000)
    spans = d["media_playing"]
    if not isinstance(spans, list) or not all(
        isinstance(s, list) and len(s) == 2 and all(type(x) is int and x >= 0 for x in s) and s[0] <= s[1]
        for s in spans
    ):
        raise InvalidSegment("media_playing must be a list of [start_ms, end_ms] offsets")
    if not isinstance(d["sha256"], str) or not SHA256.fullmatch(d["sha256"]):
        raise InvalidSegment("sha256 must be 64 lowercase hex characters")
    return SegmentMeta(d["id"], start, end, d["mic"], d["declared"], d["mode"], bitrate,
                       tuple(tuple(s) for s in spans), d["sha256"])


def day_dir(segment_id: str) -> PurePosixPath:
    """audio/2026/09/29-style shard for a segment, taken from its id."""
    y, m, d = SEGMENT_ID.fullmatch(check_id(segment_id)).groups()
    return PurePosixPath(y, m, d)
