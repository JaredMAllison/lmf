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
        return [(0.0, " hello there", -0.2)], [(0.2, 0.9)]


def put(store, audio, sid=SID, **meta):
    """Store audio and matching metadata, as a phone would."""
    store.put_audio(sid, io.BytesIO(audio), len(audio), hashlib.sha256(audio).hexdigest())
    store.put_meta(sid, json.dumps(meta_for(audio, sid=sid, **meta)).encode())
