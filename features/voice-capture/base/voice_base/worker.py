"""Turns received audio into transcript entries, oldest first. The model sits behind a small
interface so the pipeline is testable without loading one."""
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Optional, Protocol

from .audio import decode_16k_mono
from .transcripts import render, skipped_spans


class Transcriber(Protocol):
    name: str

    def transcribe(self, pcm):
        """Return (lines, speech): lines = [(start_s, text, avg_logprob)], speech = [(start_s, end_s)]."""


class WhisperTranscriber:
    def __init__(self, model: str = "small", compute_type: str = "int8"):
        from faster_whisper import WhisperModel  # heavy; loaded only in the service
        self._model = WhisperModel(model, device="cpu", compute_type=compute_type)
        self.name = f"faster-whisper {model} {compute_type}"

    def transcribe(self, pcm):
        segments, _ = self._model.transcribe(pcm, language="en", vad_filter=True)
        segments = list(segments)
        return [(s.start, s.text, s.avg_logprob) for s in segments], [(s.start, s.end) for s in segments]


def _iso(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def run_once(store, transcriber, now_ms) -> int:
    """Transcribe every pending segment, oldest first. Returns how many were written.

    A segment that cannot be decoded or transcribed gets an error record instead, so one bad
    file never blocks the queue and never disappears silently.
    """
    done = 0
    for meta in store.pending():
        store.begin_attempt(meta.id)
        try:
            pcm = decode_16k_mono(store.audio_path(meta.id))
            lines, speech = transcriber.transcribe(pcm)
            skipped = skipped_spans(speech, len(pcm) / 16000)
            text = render(meta, lines, transcriber.name, _iso(now_ms()), _iso(meta.start_ms), skipped)
            store.write_transcript(meta.id, text)
            done += 1
        except Exception as e:  # recorded, not swallowed: see store.error_path
            store.write_error(meta.id, f"{type(e).__name__}: {e}")
        store.end_attempt(meta.id)
    return done


@dataclass
class WorkerStatus:
    """What the transcription thread last did, for GET /status."""
    last_ok_ms: Optional[int] = None
    last_error: Optional[str] = None


def worker_pass(store, transcriber, now_ms, status: WorkerStatus) -> None:
    """One pass of the loop. Never raises: anything that escapes run_once is recorded in status,
    so the thread keeps running and the failure is visible instead of silent."""
    try:
        run_once(store, transcriber, now_ms)
        status.last_ok_ms, status.last_error = now_ms(), None
    except Exception as e:
        status.last_error = f"{type(e).__name__}: {e}"
