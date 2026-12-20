# Voice Capture Stage 0, Plan 2: The Base — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build the base-side service: it receives audio segments from the phone, confirms receipt, transcribes them into a transcript store of their own, and records liveness.

**Architecture:** One Python process in a container: a standard-library HTTP server plus a transcription worker thread. Pure modules (segment contract, liveness gaps, transcript rendering) sit apart from I/O (file store, audio decoding, HTTP), and the model sits behind a one-method interface so everything except the model is tested without loading one.

**Tech Stack:** Python 3.12, standard library `http.server`, `faster-whisper` 1.2.1, `av` 19.0.0 (PyAV), `numpy`, `unittest`. Docker `python:3.12-slim`.

**Spec:** `specs/004-voice-capture-stage0/spec.md`

**Built before writing:** every code block below was run on Gretchen on 2026-09-29: 32 unit tests passing, the real `small` model driven through the worker, and the built image (796 MB) smoke-tested end to end (health, upload, receipt, a 401 without the token, the transcript written). Building first found three defects, fixed here: segment ids with a trailing newline passed validation (Python's `$` matches before `\n`), nothing checked that an id's timestamp matched `start_ms` so a segment could be filed under the wrong day, and Debian images already have a `voice` group, so the image's `useradd voice` failed.

## Scope

**In:** FR-006 (base side: receipt), FR-007, FR-008, FR-013 (recording and gap detection), FR-022 (skipped spans recorded by the transcriber), FR-023 (the base accepts only Opus at 16 kHz), the constitution's container and `GET /health`, and the phone's home probe (`wearable-adr-010`).

**Out, and where it goes:**
- **Tiering old audio to backup** (FR-027) and encryption at rest on Ivy (FR-015): plan 4, alongside sync.
- **Surfacing a liveness lapse to the operator** (FR-013's second half): plan 3. This plan exposes `lapsed` for it.
- **The transcript Loom instance** (FR-026, `marlin-adr-067`): instance configuration (`loom init` against `transcripts/`, a second `mcpServers` entry). No code; see Task 8.
- **Deployment into Gretchen's compose file:** operator step in Task 8. It changes a file outside this repo.

## Global Constraints

- Python 3.12; dependencies exactly `faster-whisper==1.2.1`, `av==19.0.0`, `numpy==2.5.3`. The server uses the standard library only.
- "All LMF runtime components deploy as Docker containers with `restart: unless-stopped`." "Specs for new services must include a Dockerfile and compose snippet." (constitution)
- "Specs for new services must define at minimum a health endpoint (`GET /health` → `{"status": "ok"}`)." (constitution)
- "Audio MUST be stored outside the vault; the vault holds text and the id only." (FR-008). Data root on Marlin: `~/Documents/vault/voice/`. *`wearable-adr-002` §3 names `~/Documents/vault/audio/`; this plan keeps audio, transcripts, errors and liveness together under one `voice/` root instead.*
- "Stage 0 MUST NOT write to the inbox except via FR-028." (FR-007)
- "Passive audio and its transcripts MUST NOT be processed or stored by any third party." (FR-015). Transcription is local; the model is downloaded once into a volume.
- Every route except `/health` requires a bearer token of at least 32 characters. The LAN is reachable over WireGuard from anywhere, so network position is not authentication (`wearable-adr-010`).
- Tests run with `~/.venvs/whisper/bin/python`, which has the three dependencies. No test loads a model.

## Review Focus

1. **An id with a trailing newline, or a traversal attempt.** Expected: refused before it reaches a path. → Task 1, `test_traversal_and_junk_are_refused` (the newline case was a real defect).
2. **An id whose timestamp disagrees with `start_ms`.** Expected: refused, so no segment is filed under the wrong day. → Task 1, `test_the_id_must_carry_the_start_time`.
3. **An upload that stops halfway, or doesn't match its hash.** Expected: nothing stored, no temp file left, never transcribed. → Task 4, `test_an_interrupted_upload_leaves_nothing`.
4. **A segment the decoder or model can't handle.** Expected: an error record, and the rest of the queue still transcribes. → Task 5, `test_undecodable_audio_is_an_error_not_a_crash` and `test_a_failure_is_recorded_and_does_not_block_the_queue`.
5. **A phone whose clock is wrong.** Expected: liveness gaps are measured on the base's clock, not the phone's. → Task 6, `test_liveness_is_recorded_on_the_base_clock_and_lapses_show`.

---

### Task 1: Package skeleton and the segment contract

**Files:**
- Create: `features/voice-capture/base/voice_base/__init__.py` (empty)
- Create: `features/voice-capture/base/tests/__init__.py` (empty)
- Create: `features/voice-capture/base/tests/helpers.py`
- Create: `features/voice-capture/base/voice_base/segments.py`
- Test: `features/voice-capture/base/tests/test_segments.py`

**Interfaces:**
- Consumes: nothing.
- Produces: `SEGMENT_ID` (compiled regex, always used with `fullmatch`); `class InvalidSegment(ValueError)`; `@dataclass(frozen=True) SegmentMeta(id, start_ms, end_ms, mic, declared, mode, bitrate, media_playing, sha256)`; `check_id(sid) -> str`; `parse_meta(d: dict) -> SegmentMeta`; `day_dir(sid) -> PurePosixPath`. **This is the wire contract plan 4's phone writer must produce.** Test helpers: `SID`, `opus_bytes(seconds, hz)`, `start_of(sid)`, `meta_for(audio, sid, start_ms, **overrides)`, `FakeTranscriber`, `put(store, audio, sid, **meta)`.

- [ ] **Step 0: Create the package markers**

```bash
mkdir -p features/voice-capture/base/voice_base features/voice-capture/base/tests
touch features/voice-capture/base/voice_base/__init__.py features/voice-capture/base/tests/__init__.py
```

`tests/helpers.py` imports `voice_base.store` inside `put()` only by argument, so it works before the store exists.

- [ ] **Step 1: Write the failing test**

Create `features/voice-capture/base/tests/helpers.py`:

```python
"""Test-only helpers: real Opus audio and valid metadata, built on the fly."""
import hashlib
import io
import json

import av
import numpy as np

SID = "20260929T140000Z-0a1b2c3d"


def opus_bytes(seconds: float = 2.0, hz: float = 440.0) -> bytes:
    buf = io.BytesIO()
    out = av.open(buf, "w", format="ogg")
    stream = out.add_stream("libopus", rate=16000)
    stream.bit_rate = 24000
    stream.layout = "mono"
    t = np.arange(int(seconds * 16000)) / 16000
    pcm = (0.3 * np.sin(2 * np.pi * hz * t) * 32767).astype(np.int16)
    frame = av.AudioFrame.from_ndarray(pcm.reshape(1, -1), format="s16", layout="mono")
    frame.sample_rate = 16000
    for packet in stream.encode(frame):
        out.mux(packet)
    for packet in stream.encode(None):
        out.mux(packet)
    out.close()
    return buf.getvalue()


def start_of(sid: str) -> int:
    """The start time an id encodes, in epoch milliseconds."""
    from datetime import datetime, timezone
    return int(datetime.strptime(sid[:16], "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc).timestamp() * 1000)


def meta_for(audio: bytes, sid: str = SID, start_ms: int = None, **overrides) -> dict:
    start_ms = start_of(sid) if start_ms is None else start_ms
    doc = {
        "schema": 1, "id": sid, "start_ms": start_ms, "end_ms": start_ms + 2000,
        "mic": "throat", "declared": False, "mode": "passive", "codec": "opus",
        "sample_rate": 16000, "bitrate": 24000, "media_playing": [],
        "sha256": hashlib.sha256(audio).hexdigest(),
    }
    doc.update(overrides)
    return doc


class FakeTranscriber:
    """Stands in for the model at its interface boundary. Records what it was asked."""
    name = "fake 1"

    def __init__(self, fail_on=None):
        self.seen, self.fail_on = [], fail_on

    def transcribe(self, pcm):
        self.seen.append(len(pcm))
        if self.fail_on is not None and len(self.seen) == self.fail_on:
            raise RuntimeError("model fell over")
        return [(0.0, " hello there")], [(0.2, 0.9)]


def put(store, audio, sid=SID, **meta):
    """Store audio and matching metadata, as a phone would."""
    store.put_audio(sid, io.BytesIO(audio), len(audio), hashlib.sha256(audio).hexdigest())
    store.put_meta(sid, json.dumps(meta_for(audio, sid=sid, **meta)).encode())
```

Create `features/voice-capture/base/tests/test_segments.py`:

```python
import unittest

from voice_base.segments import InvalidSegment, check_id, day_dir, parse_meta
from tests.helpers import SID, meta_for


class SegmentIds(unittest.TestCase):
    def test_valid_id_gives_its_day(self):
        self.assertEqual(str(day_dir(SID)), "2026/09/29")

    def test_traversal_and_junk_are_refused(self):
        # Security: the id becomes a path component, so anything but the exact shape is refused.
        for bad in ["../../etc/passwd", "20260929T140000Z-0a1b2c3d/..", "", "20260929T140000Z-0A1B2C3D", SID + "\n"]:
            # A trailing newline once passed: "$" matches before it.
            with self.assertRaises(InvalidSegment, msg=repr(bad)):
                check_id(bad)


class Metadata(unittest.TestCase):
    def test_a_valid_document_parses(self):
        meta = parse_meta(meta_for(b"x"))
        self.assertEqual(meta.id, SID)
        self.assertEqual(meta.mic, "throat")

    def test_missing_and_unknown_fields_are_refused(self):
        doc = meta_for(b"x")
        del doc["mic"]
        with self.assertRaises(InvalidSegment):
            parse_meta(doc)
        with self.assertRaises(InvalidSegment):
            parse_meta(meta_for(b"x", surprise=1))

    def test_the_id_must_carry_the_start_time(self):
        # The id's timestamp files the segment by day, so it must agree with start_ms.
        with self.assertRaises(InvalidSegment):
            parse_meta(meta_for(b"x", start_ms=1_000))

    def test_values_are_checked(self):
        for override in [dict(mic="lapel"), dict(mode="loud"), dict(declared="yes"), dict(codec="mp3"),
                         dict(bitrate=24000.5), dict(end_ms=1), dict(media_playing=[[5, 1]]),
                         dict(sha256="ABC"), dict(schema=2), dict(start_ms=True)]:
            with self.assertRaises(InvalidSegment, msg=str(override)):
                parse_meta(meta_for(b"x", **override))
```

- [ ] **Step 2: Run it to make sure it fails**

Run: `cd features/voice-capture/base && ~/.venvs/whisper/bin/python -m unittest tests.test_segments -v`
Expected: `ModuleNotFoundError: No module named 'voice_base.segments'`.

- [ ] **Step 3: Write the implementation**

Create `features/voice-capture/base/voice_base/segments.py`:

```python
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
```

- [ ] **Step 4: Run the whole suite**

Run: `cd features/voice-capture/base && ~/.venvs/whisper/bin/python -m unittest discover -s tests -t .`
Expected: `OK`, every test so far passing.

- [ ] **Step 5: Commit**

```bash
git add features/voice-capture/base/voice_base/__init__.py features/voice-capture/base/voice_base/segments.py features/voice-capture/base/tests/__init__.py features/voice-capture/base/tests/helpers.py features/voice-capture/base/tests/test_segments.py
git commit -m "feat(voice-base): segment contract with strict id and metadata validation

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01YK4Hi3cmZm4ZLpE4ddGMTG"
```

---

### Task 2: Liveness gaps

**Files:**
- Create: `features/voice-capture/base/voice_base/liveness.py`
- Test: `features/voice-capture/base/tests/test_liveness.py`

**Interfaces:**
- Consumes: nothing.
- Produces: `gaps(times_ms, since_ms, until_ms, threshold_ms=300_000) -> list[tuple[int, int]]`. The window edges count, so an agent that is silent right now shows a gap ending at `until_ms`.

- [ ] **Step 1: Write the failing test**

Create `features/voice-capture/base/tests/test_liveness.py`:

```python
import unittest

from voice_base.liveness import gaps


class Gaps(unittest.TestCase):
    def test_regular_signals_have_no_gaps(self):
        self.assertEqual(gaps(range(0, 3_600_001, 60_000), 0, 3_600_000, 300_000), [])

    def test_a_long_silence_is_a_gap(self):
        self.assertEqual(gaps([0, 60_000, 700_000, 760_000], 0, 760_000, 300_000), [(60_000, 700_000)])

    def test_an_agent_dead_right_now_is_a_gap_to_now(self):
        # FR-013: the lapse is visible while it is happening, not only after the agent returns.
        self.assertEqual(gaps([0, 60_000], 0, 1_000_000, 300_000), [(60_000, 1_000_000)])

    def test_no_signals_at_all_is_one_gap(self):
        self.assertEqual(gaps([], 0, 1_000_000, 300_000), [(0, 1_000_000)])

    def test_exactly_the_threshold_is_not_a_gap(self):
        # SC-005: "no gap longer than 5 minutes".
        self.assertEqual(gaps([0, 300_000], 0, 300_000, 300_000), [])
```

- [ ] **Step 2: Run it to make sure it fails**

Run: `cd features/voice-capture/base && ~/.venvs/whisper/bin/python -m unittest tests.test_liveness -v`
Expected: `ModuleNotFoundError: No module named 'voice_base.liveness'`.

- [ ] **Step 3: Write the implementation**

Create `features/voice-capture/base/voice_base/liveness.py`:

```python
"""Liveness gaps (FR-013, SC-005). Pure: takes receive times, returns gaps."""


def gaps(times_ms, since_ms: int, until_ms: int, threshold_ms: int = 300_000):
    """Spans in [since_ms, until_ms] longer than threshold_ms with no signal.

    The window edges count: silence from since_ms to the first signal, and from the last signal
    to until_ms (an agent that is dead right now), are gaps too.
    """
    points = sorted(t for t in times_ms if since_ms <= t <= until_ms)
    edges = [since_ms, *points, until_ms]
    return [(a, b) for a, b in zip(edges, edges[1:]) if b - a > threshold_ms]
```

- [ ] **Step 4: Run the whole suite**

Run: `cd features/voice-capture/base && ~/.venvs/whisper/bin/python -m unittest discover -s tests -t .`
Expected: `OK`, every test so far passing.

- [ ] **Step 5: Commit**

```bash
git add features/voice-capture/base/voice_base/liveness.py features/voice-capture/base/tests/test_liveness.py
git commit -m "feat(voice-base): liveness gap detection

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01YK4Hi3cmZm4ZLpE4ddGMTG"
```

---

### Task 3: Transcript entries

**Files:**
- Create: `features/voice-capture/base/voice_base/transcripts.py`
- Test: `features/voice-capture/base/tests/test_transcripts.py`

**Interfaces:**
- Consumes: `SegmentMeta`, `parse_meta` (Task 1).
- Produces: `skipped_spans(speech, duration_s, min_gap_s=1.0) -> list[tuple[float, float]]`; `render(meta, lines, model, transcribed_at, recorded_start, skipped) -> str`. The Markdown frontmatter holds only validated or generated values; transcript text goes in the body.

- [ ] **Step 1: Write the failing test**

Create `features/voice-capture/base/tests/test_transcripts.py`:

```python
import unittest

from voice_base.segments import parse_meta
from voice_base.transcripts import render, skipped_spans
from tests.helpers import meta_for


class Skipped(unittest.TestCase):
    def test_silence_around_and_between_speech_is_recorded(self):
        self.assertEqual(skipped_spans([(2.0, 3.0), (6.0, 7.5)], 10.0), [(0.0, 2.0), (3.0, 6.0), (7.5, 10.0)])

    def test_short_pauses_are_not_listed(self):
        self.assertEqual(skipped_spans([(0.0, 3.0), (3.5, 5.0)], 5.0), [])

    def test_no_speech_means_all_skipped(self):
        self.assertEqual(skipped_spans([], 30.0), [(0.0, 30.0)])


class Render(unittest.TestCase):
    def test_entry_is_marked_derived_and_linked_to_its_audio(self):
        # FR-007, US1 scenario 1.
        meta = parse_meta(meta_for(b"x", media_playing=[[0, 500]]))
        text = render(meta, [(0.0, " hello"), (65.2, "again ")], "fake 1", "2026-09-29T14:05:00Z", "2026-09-29T14:00:00Z", [(1.0, 65.0)])
        self.assertIn("provenance: derived\n", text)
        self.assertIn(f"audio: audio/2026/09/29/{meta.id}.opus\n", text)
        self.assertIn("model: fake 1\n", text)
        self.assertIn("media_playing: [[0, 500]]\n", text)
        self.assertIn("skipped: [[1.0, 65.0]]\n", text)
        self.assertTrue(text.endswith("[00:00] hello\n[01:05] again\n"))
```

- [ ] **Step 2: Run it to make sure it fails**

Run: `cd features/voice-capture/base && ~/.venvs/whisper/bin/python -m unittest tests.test_transcripts -v`
Expected: `ModuleNotFoundError: No module named 'voice_base.transcripts'`.

- [ ] **Step 3: Write the implementation**

Create `features/voice-capture/base/voice_base/transcripts.py`:

```python
"""Transcript entries as Markdown, for their own Loom index (marlin-adr-067). Pure."""


def skipped_spans(speech, duration_s: float, min_gap_s: float = 1.0):
    """The complement of the speech intervals within [0, duration_s], gaps under min_gap_s dropped.

    The recorder keeps everything (FR-022); skipping silence is the transcriber's job, and the
    skipped spans are recorded so nothing disappears silently.
    """
    out, cursor = [], 0.0
    for start, end in sorted(speech):
        if start - cursor >= min_gap_s:
            out.append((round(cursor, 2), round(start, 2)))
        cursor = max(cursor, end)
    if duration_s - cursor >= min_gap_s:
        out.append((round(cursor, 2), round(duration_s, 2)))
    return out


def _ts(seconds: float) -> str:
    m, s = divmod(int(seconds), 60)
    return f"{m:02d}:{s:02d}"


def render(meta, lines, model: str, transcribed_at: str, recorded_start: str, skipped) -> str:
    """One transcript entry. Every value in the frontmatter is validated or generated, never free text."""
    media = [list(s) for s in meta.media_playing]
    body = "\n".join(f"[{_ts(start)}] {text.strip()}" for start, text in lines if text.strip())
    return (
        "---\n"
        "type: voice-transcript\n"
        "provenance: derived\n"
        f"segment: {meta.id}\n"
        f"audio: audio/{meta.id[0:4]}/{meta.id[4:6]}/{meta.id[6:8]}/{meta.id}.opus\n"
        f"model: {model}\n"
        f"transcribed_at: {transcribed_at}\n"
        f"recorded_start: {recorded_start}\n"
        f"mic: {meta.mic}\n"
        f"mode: {meta.mode}\n"
        f"declared: {'true' if meta.declared else 'false'}\n"
        f"media_playing: {media}\n"
        f"skipped: {[list(s) for s in skipped]}\n"
        "---\n\n"
        f"{body}\n"
    )
```

- [ ] **Step 4: Run the whole suite**

Run: `cd features/voice-capture/base && ~/.venvs/whisper/bin/python -m unittest discover -s tests -t .`
Expected: `OK`, every test so far passing.

- [ ] **Step 5: Commit**

```bash
git add features/voice-capture/base/voice_base/transcripts.py features/voice-capture/base/tests/test_transcripts.py
git commit -m "feat(voice-base): transcript entries with provenance and skipped spans

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01YK4Hi3cmZm4ZLpE4ddGMTG"
```

---

### Task 4: The segment store

**Files:**
- Create: `features/voice-capture/base/voice_base/store.py`
- Test: `features/voice-capture/base/tests/test_store.py`

**Interfaces:**
- Consumes: `InvalidSegment`, `check_id`, `day_dir`, `parse_meta` (Task 1).
- Produces: `class Conflict(Exception)`; `class SegmentStore(root)` with `audio_path`, `meta_path`, `transcript_path`, `error_path`, `put_audio(sid, stream, length, sha256) -> "created" | "same"`, `put_meta(sid, raw: bytes) -> "created" | "same"`, `meta(sid)`, `received(sid) -> bool`, `pending() -> list[SegmentMeta]` (oldest first), `write_transcript`, `write_error`, `record_liveness(received_ms, agent, mode)`, `liveness_times() -> list[int]`. Every write is temp-file, fsync, rename.

- [ ] **Step 1: Write the failing test**

Create `features/voice-capture/base/tests/test_store.py`:

```python
import hashlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from voice_base.segments import InvalidSegment
from voice_base.store import Conflict, SegmentStore
from tests.helpers import SID, meta_for, opus_bytes, put


class Store(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = SegmentStore(Path(self.tmp.name))
        self.audio = opus_bytes()

    def tearDown(self):
        self.tmp.cleanup()

    def test_received_only_when_both_parts_match(self):
        s = self.store
        self.assertFalse(s.audio_path(SID).exists())
        s.put_audio(SID, io.BytesIO(self.audio), len(self.audio), hashlib.sha256(self.audio).hexdigest())
        self.assertFalse(s.received(SID))  # no metadata yet: the phone must keep its copy
        s.put_meta(SID, json.dumps(meta_for(self.audio)).encode())
        self.assertTrue(s.received(SID))

    def test_audio_that_does_not_match_its_hash_is_not_stored(self):
        with self.assertRaises(InvalidSegment):
            self.store.put_audio(SID, io.BytesIO(self.audio), len(self.audio), "0" * 64)
        self.assertFalse(self.store.audio_path(SID).exists())
        self.assertEqual([p.name for p in self.store.audio_path(SID).parent.iterdir()], [])  # no temp left

    def test_an_interrupted_upload_leaves_nothing(self):
        # Edge case: a sync interrupted mid-file is never transcribed or duplicated.
        with self.assertRaises(InvalidSegment):
            self.store.put_audio(SID, io.BytesIO(self.audio[:100]), len(self.audio), hashlib.sha256(self.audio).hexdigest())
        self.assertEqual(list(self.store.audio_path(SID).parent.iterdir()), [])

    def test_resending_is_idempotent_and_different_content_conflicts(self):
        put(self.store, self.audio)
        sha = hashlib.sha256(self.audio).hexdigest()
        self.assertEqual(self.store.put_audio(SID, io.BytesIO(self.audio), len(self.audio), sha), "same")
        other = opus_bytes(hz=880)
        with self.assertRaises(Conflict):
            self.store.put_audio(SID, io.BytesIO(other), len(other), hashlib.sha256(other).hexdigest())
        with self.assertRaises(Conflict):
            self.store.put_meta(SID, json.dumps(meta_for(self.audio, mic="open")).encode())

    def test_metadata_must_name_the_same_segment(self):
        with self.assertRaises(InvalidSegment):
            self.store.put_meta("20260929T140000Z-ffffffff", json.dumps(meta_for(self.audio)).encode())
```

- [ ] **Step 2: Run it to make sure it fails**

Run: `cd features/voice-capture/base && ~/.venvs/whisper/bin/python -m unittest tests.test_store -v`
Expected: `ModuleNotFoundError: No module named 'voice_base.store'`.

- [ ] **Step 3: Write the implementation**

Create `features/voice-capture/base/voice_base/store.py`:

```python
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


def _atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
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
        path.parent.mkdir(parents=True, exist_ok=True)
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

    def record_liveness(self, received_ms: int, agent: str, mode: str) -> None:
        """Append one signal. Appends of one short line are atomic enough for a single writer."""
        path = self.root / "liveness" / "liveness.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a") as f:
            f.write(json.dumps({"received_ms": received_ms, "agent": agent, "mode": mode}) + "\n")

    def liveness_times(self):
        path = self.root / "liveness" / "liveness.jsonl"
        if not path.exists():
            return []
        return [json.loads(line)["received_ms"] for line in path.read_text().splitlines() if line.strip()]
```

- [ ] **Step 4: Run the whole suite**

Run: `cd features/voice-capture/base && ~/.venvs/whisper/bin/python -m unittest discover -s tests -t .`
Expected: `OK`, every test so far passing.

- [ ] **Step 5: Commit**

```bash
git add features/voice-capture/base/voice_base/store.py features/voice-capture/base/tests/test_store.py
git commit -m "feat(voice-base): atomic segment store with receipt and idempotent uploads

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01YK4Hi3cmZm4ZLpE4ddGMTG"
```

---

### Task 5: Audio decoding and the transcription worker

**Files:**
- Create: `features/voice-capture/base/voice_base/audio.py`
- Create: `features/voice-capture/base/voice_base/worker.py`
- Test: `features/voice-capture/base/tests/test_worker.py`

**Interfaces:**
- Consumes: `SegmentStore` (Task 4), `render`, `skipped_spans` (Task 3).
- Produces: `decode_16k_mono(path) -> np.ndarray` (float32); `class Transcriber(Protocol)` with `name` and `transcribe(pcm) -> (lines, speech)`; `class WhisperTranscriber(model="small", compute_type="int8")`; `run_once(store, transcriber, now_ms) -> int`. `faster_whisper` is imported inside `WhisperTranscriber.__init__` only, so tests never load it.

- [ ] **Step 1: Write the failing test**

Create `features/voice-capture/base/tests/test_worker.py`:

```python
import tempfile
import unittest
from pathlib import Path

from voice_base.store import SegmentStore
from voice_base.worker import run_once
from tests.helpers import SID, FakeTranscriber, opus_bytes, put


class Worker(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = SegmentStore(Path(self.tmp.name))

    def tearDown(self):
        self.tmp.cleanup()

    def test_received_segments_become_transcripts_oldest_first(self):
        # SC-001 at the base; edge case "transcripts arrive late and in order".
        late, early = "20260929T150000Z-00000002", "20260929T140000Z-00000001"
        put(self.store, opus_bytes(1.0), sid=late)
        put(self.store, opus_bytes(2.0), sid=early)
        fake = FakeTranscriber()
        self.assertEqual(run_once(self.store, fake, lambda: 0), 2)
        self.assertEqual(len(fake.seen), 2)
        self.assertAlmostEqual(fake.seen[0] / 16000, 2.0, delta=0.05)  # the early one went first
        text = self.store.transcript_path(early).read_text()
        self.assertIn("[00:00] hello there", text)
        self.assertEqual(self.store.pending(), [])

    def test_nothing_is_written_to_any_inbox(self):
        # FR-007: transcripts go to their own store only.
        put(self.store, opus_bytes())
        run_once(self.store, FakeTranscriber(), lambda: 0)
        written = sorted(str(p.relative_to(self.tmp.name)) for p in Path(self.tmp.name).rglob("*") if p.is_file())
        self.assertEqual(written, [f"audio/2026/09/29/{SID}.json", f"audio/2026/09/29/{SID}.opus", f"transcripts/2026/09/29/{SID}.md"])

    def test_a_failure_is_recorded_and_does_not_block_the_queue(self):
        put(self.store, opus_bytes(), sid="20260929T140000Z-00000001")
        put(self.store, opus_bytes(), sid="20260929T140000Z-00000002")
        self.assertEqual(run_once(self.store, FakeTranscriber(fail_on=1), lambda: 0), 1)
        self.assertIn("model fell over", self.store.error_path("20260929T140000Z-00000001").read_text())
        self.assertTrue(self.store.transcript_path("20260929T140000Z-00000002").exists())
        self.assertEqual(self.store.pending(), [])  # the failed one is not retried forever

    def test_undecodable_audio_is_an_error_not_a_crash(self):
        junk = b"not opus at all"
        put(self.store, junk)
        self.assertEqual(run_once(self.store, FakeTranscriber(), lambda: 0), 0)
        self.assertTrue(self.store.error_path(SID).exists())
```

- [ ] **Step 2: Run it to make sure it fails**

Run: `cd features/voice-capture/base && ~/.venvs/whisper/bin/python -m unittest tests.test_worker -v`
Expected: `ModuleNotFoundError: No module named 'voice_base.worker'`.

- [ ] **Step 3: Write the implementation**

Create `features/voice-capture/base/voice_base/audio.py`:

```python
"""Opus in, 16 kHz mono float32 out. PyAV directly, because faster-whisper 1.2.1's own file
loading breaks on PyAV 19 (seen 2026-09-29)."""
import av
import numpy as np


def decode_16k_mono(path) -> np.ndarray:
    resampler = av.AudioResampler(format="flt", layout="mono", rate=16000)
    chunks = []
    with av.open(str(path)) as container:
        for frame in container.decode(audio=0):
            chunks.extend(f.to_ndarray().reshape(-1) for f in resampler.resample(frame))
    chunks.extend(f.to_ndarray().reshape(-1) for f in resampler.resample(None))
    return np.concatenate(chunks) if chunks else np.zeros(0, dtype=np.float32)
```

Create `features/voice-capture/base/voice_base/worker.py`:

```python
"""Turns received audio into transcript entries, oldest first. The model sits behind a small
interface so the pipeline is testable without loading one."""
from datetime import datetime, timezone
from typing import Protocol

from .audio import decode_16k_mono
from .transcripts import render, skipped_spans


class Transcriber(Protocol):
    name: str

    def transcribe(self, pcm):
        """Return (lines, speech): lines = [(start_s, text)], speech = [(start_s, end_s)]."""


class WhisperTranscriber:
    def __init__(self, model: str = "small", compute_type: str = "int8"):
        from faster_whisper import WhisperModel  # heavy; loaded only in the service
        self._model = WhisperModel(model, device="cpu", compute_type=compute_type)
        self.name = f"faster-whisper {model} {compute_type}"

    def transcribe(self, pcm):
        segments, _ = self._model.transcribe(pcm, language="en", vad_filter=True)
        segments = list(segments)
        return [(s.start, s.text) for s in segments], [(s.start, s.end) for s in segments]


def _iso(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def run_once(store, transcriber, now_ms) -> int:
    """Transcribe every pending segment, oldest first. Returns how many were written.

    A segment that cannot be decoded or transcribed gets an error record instead, so one bad
    file never blocks the queue and never disappears silently.
    """
    done = 0
    for meta in store.pending():
        try:
            pcm = decode_16k_mono(store.audio_path(meta.id))
            lines, speech = transcriber.transcribe(pcm)
            skipped = skipped_spans(speech, len(pcm) / 16000)
            text = render(meta, lines, transcriber.name, _iso(now_ms()), _iso(meta.start_ms), skipped)
            store.write_transcript(meta.id, text)
            done += 1
        except Exception as e:  # recorded, not swallowed: see store.error_path
            store.write_error(meta.id, f"{type(e).__name__}: {e}")
    return done
```

- [ ] **Step 4: Run the whole suite**

Run: `cd features/voice-capture/base && ~/.venvs/whisper/bin/python -m unittest discover -s tests -t .`
Expected: `OK`, every test so far passing.

- [ ] **Step 5: Commit**

```bash
git add features/voice-capture/base/voice_base/audio.py features/voice-capture/base/voice_base/worker.py features/voice-capture/base/tests/test_worker.py
git commit -m "feat(voice-base): oldest-first transcription worker with recorded failures

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01YK4Hi3cmZm4ZLpE4ddGMTG"
```

---

### Task 6: The HTTP server and entry point

**Files:**
- Create: `features/voice-capture/base/voice_base/server.py`
- Create: `features/voice-capture/base/voice_base/__main__.py`
- Test: `features/voice-capture/base/tests/test_server.py`

**Interfaces:**
- Consumes: `SegmentStore`, `Conflict` (Task 4), `InvalidSegment` (Task 1), `gaps` (Task 2), `WhisperTranscriber`, `run_once` (Task 5).
- Produces: `make_server(store, token, host="0.0.0.0", port=7840, clock=now_ms) -> ThreadingHTTPServer`; the routes in the module docstring. **Plan 3 probes `GET /health` for home and posts `/liveness`; plan 4 uses the segment routes.**

- [ ] **Step 1: Write the failing test**

Create `features/voice-capture/base/tests/test_server.py`:

```python
import hashlib
import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from voice_base.server import make_server
from voice_base.store import SegmentStore
from tests.helpers import SID, meta_for, opus_bytes

TOKEN = "t" * 40


class Server(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.clock = [1_000_000]
        self.server = make_server(SegmentStore(Path(self.tmp.name)), TOKEN, host="127.0.0.1", port=0, clock=lambda: self.clock[0])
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
```

- [ ] **Step 2: Run it to make sure it fails**

Run: `cd features/voice-capture/base && ~/.venvs/whisper/bin/python -m unittest tests.test_server -v`
Expected: `ModuleNotFoundError: No module named 'voice_base.server'`.

- [ ] **Step 3: Write the implementation**

Create `features/voice-capture/base/voice_base/server.py`:

```python
"""The base's HTTP surface. Standard library only, like Marlin's webhook.

    GET  /health                   {"status": "ok"}; unauthenticated, the phone's home probe
    PUT  /segments/<id>/audio      body = Opus bytes, header X-Sha256
    PUT  /segments/<id>/meta       body = segment metadata JSON
    GET  /segments/<id>            {"id", "received"}; the receipt the phone deletes on (FR-006)
    POST /liveness                 {"agent", "mode"}; recorded with the base's own clock
    GET  /liveness/gaps?since_ms=&threshold_ms=   gaps up to now, including a current lapse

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
from .store import Conflict

MAX_AUDIO_BYTES = 64 * 1024 * 1024  # a 1-hour segment at 24 kbps is about 11 MB
MAX_JSON_BYTES = 64 * 1024
SEGMENT_ROUTE = re.compile(r"^/segments/([^/]+)(?:/(audio|meta))?$")


def now_ms() -> int:
    return int(time.time() * 1000)


def make_handler(store, token: str, clock=now_ms):
    expected = f"Bearer {token}".encode()

    class Handler(BaseHTTPRequestHandler):
        server_version = "voice-base"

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
            if urlparse(self.path).path != "/liveness":
                return self._send(404, {"error": "not found"})
            n = self._length(MAX_JSON_BYTES)
            if n is None:
                return
            try:
                doc = json.loads(self.rfile.read(n))
                agent, mode = doc["agent"], doc["mode"]
                if not (isinstance(agent, str) and 0 < len(agent) <= 64 and mode in {"off", "passive", "active"}):
                    raise ValueError
            except (ValueError, KeyError, TypeError):
                return self._send(400, {"error": 'expected {"agent": str, "mode": "off|passive|active"}'})
            store.record_liveness(clock(), agent, mode)
            self._send(200, {"recorded": True})

    return Handler


def make_server(store, token: str, host: str = "0.0.0.0", port: int = 7840, clock=now_ms):
    if not token or len(token) < 32:
        raise ValueError("refusing to start: the token must be at least 32 characters")
    return ThreadingHTTPServer((host, port), make_handler(store, token, clock))
```

Create `features/voice-capture/base/voice_base/__main__.py`:

```python
"""Run the base: the HTTP server plus the transcription worker thread.

Configuration is environment only (instance config, not code):
    VOICE_BASE_DATA        data root (audio, transcripts, errors, liveness)
    VOICE_BASE_TOKEN_FILE  file holding the bearer token
    VOICE_BASE_PORT        default 7840
    VOICE_BASE_MODEL       default small
    VOICE_BASE_POLL_S      seconds between transcription passes, default 30
"""
import os
import sys
import threading
import time
from pathlib import Path

from .server import make_server, now_ms
from .store import SegmentStore
from .worker import WhisperTranscriber, run_once


def main() -> int:
    store = SegmentStore(Path(os.environ["VOICE_BASE_DATA"]))
    token = Path(os.environ["VOICE_BASE_TOKEN_FILE"]).read_text().strip()
    server = make_server(store, token, port=int(os.environ.get("VOICE_BASE_PORT", "7840")))
    transcriber = WhisperTranscriber(os.environ.get("VOICE_BASE_MODEL", "small"))
    poll = float(os.environ.get("VOICE_BASE_POLL_S", "30"))

    def work():
        while True:
            run_once(store, transcriber, now_ms)
            time.sleep(poll)

    threading.Thread(target=work, daemon=True, name="transcriber").start()
    print(f"voice-base listening on :{server.server_address[1]}", flush=True)
    server.serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())
```

- [ ] **Step 4: Run the whole suite**

Run: `cd features/voice-capture/base && ~/.venvs/whisper/bin/python -m unittest discover -s tests -t .`
Expected: `OK`, every test so far passing.

- [ ] **Step 5: Commit**

```bash
git add features/voice-capture/base/voice_base/server.py features/voice-capture/base/voice_base/__main__.py features/voice-capture/base/tests/test_server.py
git commit -m "feat(voice-base): token-guarded HTTP surface and service entry point

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01YK4Hi3cmZm4ZLpE4ddGMTG"
```

---

### Task 7: Container, compose snippet and README

**Files:**
- Create: `features/voice-capture/base/requirements.txt`
- Create: `features/voice-capture/base/Dockerfile`
- Create: `features/voice-capture/base/.dockerignore`
- Create: `features/voice-capture/base/compose.snippet.yml`
- Modify: `features/voice-capture/README.md` (full replacement below)

**Interfaces:**
- Consumes: the `voice_base` package (Tasks 1–6).
- Produces: image `voice-base`, listening on 7840, data at `/data`, token at `VOICE_BASE_TOKEN_FILE`, model cache at `/models`.

- [ ] **Step 1: Write the packaging files**

Create `features/voice-capture/base/requirements.txt`:

```text
# Pinned to the versions tested on Gretchen 2026-09-29.
faster-whisper==1.2.1
av==19.0.0
numpy==2.5.3
```

Create `features/voice-capture/base/Dockerfile`:

```dockerfile
FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY voice_base ./voice_base
# The model is downloaded on first start into this volume, not baked into the image.
ENV HF_HOME=/models
# "voice" is already a Debian system group, so the user has its own name.
RUN useradd --uid 1001 --create-home voicebase
USER voicebase
EXPOSE 7840
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:7840/health')"
CMD ["python", "-m", "voice_base"]
```

Create `features/voice-capture/base/.dockerignore`:

```text
tests/
__pycache__/
*.pyc
```

Create `features/voice-capture/base/compose.snippet.yml`:

```yaml
# Add under services: in the instance's docker-compose.yml. Paths are Marlin's (instance config).
  voice-base:
    build: ./lmf/features/voice-capture/base
    environment:
      - VOICE_BASE_DATA=/data
      - VOICE_BASE_TOKEN_FILE=/run/secrets/voice-base-token
      - VOICE_BASE_PORT=7840
      - VOICE_BASE_MODEL=small
    volumes:
      - /home/operator/Documents/vault/voice:/data            # outside the vault (FR-008)
      - /home/operator/.config/voice-base/token:/run/secrets/voice-base-token:ro
      - voice-base-models:/models
    ports:
      - "7840:7840"
    restart: unless-stopped
```

- [ ] **Step 2: Build the image**

Run: `docker build -q -t voice-base:test features/voice-capture/base/`
Expected: a `sha256:` image id. The image is about 800 MB.

- [ ] **Step 3: Smoke-test the container end to end**

This is the container's test: health, an authenticated upload, a receipt, a refused request without the token, and a transcript on disk. It reuses the model already cached on Gretchen, so nothing is downloaded.

```bash
S=$PWD/.superpowers/smoke; rm -rf $S; mkdir -p $S/data
python3 -c "import secrets; print(secrets.token_hex(24))" > $S/token; chmod 600 $S/token
(cd features/voice-capture/base/ && ~/.venvs/whisper/bin/python -c "
from tests.helpers import opus_bytes, meta_for; import json
a = opus_bytes(3.0); open('$S/seg.opus', 'wb').write(a); open('$S/seg.json', 'w').write(json.dumps(meta_for(a)))")
docker run -d --name voice-base-smoke -e VOICE_BASE_DATA=/data -e VOICE_BASE_TOKEN_FILE=/run/secrets/t -e VOICE_BASE_POLL_S=2 \
  -v $S/data:/data -v $S/token:/run/secrets/t:ro -v $HOME/.cache/huggingface:/models -p 127.0.0.1:17840:7840 voice-base:test
for i in $(seq 1 60); do curl -sf localhost:17840/health >/dev/null && break; sleep 2; done
T=$(cat $S/token); SID=20260929T140000Z-0a1b2c3d
curl -s localhost:17840/health; echo
curl -s -X PUT -H "Authorization: Bearer $T" -H "X-Sha256: $(sha256sum $S/seg.opus | cut -d' ' -f1)" --data-binary @$S/seg.opus localhost:17840/segments/$SID/audio; echo
curl -s -X PUT -H "Authorization: Bearer $T" --data-binary @$S/seg.json localhost:17840/segments/$SID/meta; echo
curl -s -H "Authorization: Bearer $T" localhost:17840/segments/$SID; echo
curl -s -o /dev/null -w '%{http_code}\n' localhost:17840/segments/$SID
for i in $(seq 1 60); do [ -f $S/data/transcripts/2026/09/29/$SID.md ] && break; sleep 2; done
grep -E '^(provenance|model|skipped):' $S/data/transcripts/2026/09/29/$SID.md
docker rm -f voice-base-smoke; rm -rf $S
```

Expected, in order: `{"status": "ok"}`; `"result": "created"` twice; `"received": true`; `401`; then `provenance: derived`, `model: faster-whisper small int8`, `skipped: [[0.0, 3.0]]` (a tone has no speech, so all of it is skipped).

- [ ] **Step 4: Replace the feature README**

Replace `features/voice-capture/README.md` with:

````markdown
# Voice capture

Body-worn voice capture for an LMF instance: declared modes (Off, Passive, Active), a guard that only
ever lowers the mode, declared mic identity, local-first audio, and transcription on the base.

- **Spec:** `specs/004-voice-capture-stage0/spec.md`
- **Governing decisions:** `wearable-adr-001`, `-002`, `-003`, `-008`, `-009`, `-010`; `marlin-adr-005`, `-040`, `-049`, `-067`
- **Plans:** `specs/004-voice-capture-stage0/plans/` (`p1-core.md`, `p2-base.md`, …)

## Layout

| Path | What | Runs on |
|---|---|---|
| `android/core/` | The pure core: modes, guard, home tracking, mic declaration, the frame tee. No Android code. | Any JVM, tests on the build host |
| `android/app/` | The Android capture agent (plan 3 onward) | The phone |
| `base/` | Receiver, transcriber, transcript store, liveness recorder | The base, in Docker |

## Build and test

The toolchain is home-directory only (`wearable-adr-009`):

```
JAVA_HOME=$HOME/.local/opt/jdk-17.0.20.1+1 $HOME/.local/opt/gradle-9.7.1/bin/gradle -p features/voice-capture/android :core:test
cd features/voice-capture/base && ~/.venvs/whisper/bin/python -m unittest discover -s tests -t .
```

The base tests need a Python with `faster-whisper`, `av` and `numpy` (`requirements.txt`). They never load a model.

## The base

A standard-library HTTP service on port 7840. Everything except `/health` needs `Authorization: Bearer <token>`,
because the LAN is reachable over WireGuard from anywhere (`wearable-adr-010`).

| Route | Purpose |
|---|---|
| `GET /health` | `{"status": "ok"}`; the phone's home probe |
| `PUT /segments/<id>/audio` | Opus bytes, header `X-Sha256` |
| `PUT /segments/<id>/meta` | Segment metadata JSON (contract: `base/voice_base/segments.py`) |
| `GET /segments/<id>` | `{"received": true}` once audio and metadata match; the phone deletes its copy only then (FR-006) |
| `POST /liveness` | `{"agent", "mode"}`, recorded on the base's clock |
| `GET /liveness/gaps?since_ms=&threshold_ms=` | Gaps up to now, and whether the agent is lapsed right now |

Data lives under one root outside the vault (FR-008): `audio/YYYY/MM/DD/<id>.opus` and `.json`,
`transcripts/YYYY/MM/DD/<id>.md`, `errors/`, `liveness/`. Transcripts are Markdown with provenance frontmatter,
meant for **their own** Loom index (`marlin-adr-067`). Nothing is written to any inbox (FR-007).

Deploy with `base/compose.snippet.yml`. Configuration is environment only: `VOICE_BASE_DATA`, `VOICE_BASE_TOKEN_FILE`,
`VOICE_BASE_PORT`, `VOICE_BASE_MODEL`, `VOICE_BASE_POLL_S`.

## Safety properties the core guarantees

1. Only an operator action raises the mode. The guard and a detach only lower it.
2. Every step ends with a guard check, so no mode runs under conditions that forbid it.
3. Off is sticky: restored conditions never resume recording.
4. On detach: stop, seal, revoke, Off, announce, in that order.
5. The file writer sees every frame; the live feed may lose frames, never the writer.
6. Home means the base answered over a non-VPN route (`wearable-adr-010`).

These are checked over every three-step input sequence and 20,000 random thirty-step sequences
(`ModeMachineInvariantTest`).
````

- [ ] **Step 5: Run the whole suite and commit**

Run: `cd features/voice-capture/base && ~/.venvs/whisper/bin/python -m unittest discover -s tests -t .`
Expected: `OK`, 32 tests.

```bash
git add features/voice-capture/base/requirements.txt features/voice-capture/base/Dockerfile features/voice-capture/base/.dockerignore features/voice-capture/base/compose.snippet.yml features/voice-capture/README.md
git commit -m "feat(voice-base): container, compose snippet and README

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01YK4Hi3cmZm4ZLpE4ddGMTG"
```

---

### Task 8: Record the result, and hand over the operator steps

**Files:**
- Modify: `specs/004-voice-capture-stage0/spec.md` (status line only)

- [ ] **Step 1: Run both suites from clean**

Run: `cd features/voice-capture/base && ~/.venvs/whisper/bin/python -m unittest discover -s tests -t .`
Expected: `Ran 32 tests`, `OK`.

Run: `JAVA_HOME=$HOME/.local/opt/jdk-17.0.20.1+1 $HOME/.local/opt/gradle-9.7.1/bin/gradle -p features/voice-capture/android --console=plain -q clean :core:test`
Expected: exit 0 (plan 1's core is untouched).

- [ ] **Step 2: Mark progress on the spec**

In `specs/004-voice-capture-stage0/spec.md`, change `**Status**: Draft — plan 1 (pure core) implemented` to `**Status**: Draft — plans 1 (pure core) and 2 (base) implemented`.

- [ ] **Step 3: Commit**

```bash
git add specs/004-voice-capture-stage0/spec.md
git commit -m "docs(004): plan 2 (base) implemented

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01YK4Hi3cmZm4ZLpE4ddGMTG"
```

- [ ] **Step 4: List the operator steps. Do not perform them.**

These change files outside this repository and start a long-running service. Report them to the operator:

1. **Create the token:** `mkdir -p ~/.config/voice-base && python3 -c "import secrets; print(secrets.token_hex(24))" > ~/.config/voice-base/token && chmod 600 ~/.config/voice-base/token`
2. **Create the data root:** `mkdir -p ~/Documents/vault/voice`
3. **Add the service:** paste `compose.snippet.yml` under `services:` in `~/git/docker-compose.yml`, add `voice-base-models:` under `volumes:`, fix the `build:` path to wherever the LMF checkout lives relative to `~/git`, then `docker compose up -d voice-base`.
4. **The transcript index** (FR-026): **do not add it as a Claude Code MCP server.** ⚠️ *Corrected 2026-09-29, before anything was wired:* an MCP server in a Claude Code session sends what it returns to Anthropic, and FR-015 says passive transcripts *"MUST NOT be processed or stored by any third party."* `marlin-adr-067` is about Claude **session** transcripts, not voice; only its "separate index" shape applies here. A voice-transcript index is for **local** consumers only (the Steam Deck candidate extractor, a local Ariel) and waits for one to exist. Never point the vault's Loom at `voice/` either.
5. **Backups:** confirm whether the nightly restic run to Ivy covers `~/Documents/vault/voice/`. Plan 4 depends on it for tiering.
