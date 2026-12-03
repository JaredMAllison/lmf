#!/usr/bin/env python3
"""Score a throat-mic bench recording against a Harvard sentence list.

A diagnostic for mic placement and input gain, NOT SC-006: SC-006 is the
operator's own judgement of usefulness, which no accuracy number replaces.

Usage:
    ~/.venvs/whisper/bin/python score_harvard.py RECORDING [--rate 48000] [--model small]

RECORDING is an Audacity 4 project (.aup4) or a mono/stereo 16-bit .wav.
One read of the list per recording, in any order. Spoken preamble, sign-off
and asides ("position two...", "end transcription") are not counted as errors.
"""

import argparse
import re
import sqlite3
import sys
import wave
from pathlib import Path

import numpy as np

# IEEE 1969 Recommended Practice for Speech Quality Measurements, List 1.
HARVARD = {
    1: [
        "The birch canoe slid on the smooth planks.",
        "Glue the sheet to the dark blue background.",
        "It's easy to tell the depth of a well.",
        "These days a chicken leg is a rare dish.",
        "Rice is often served in round bowls.",
        "The juice of lemons makes fine punch.",
        "The box was thrown beside the parked truck.",
        "The hogs were fed chopped corn and garbage.",
        "Four hours of steady work faced us.",
        "A large size in stockings is hard to sell.",
    ],
}

WHISPER_RATE = 16000
CONTRACTIONS = {"it's": "it is", "that's": "that is", "i'm": "i am", "don't": "do not"}


# --- I/O: loading audio -----------------------------------------------------

def load_aup4(path: Path) -> np.ndarray:
    """Concatenate an .aup4 project's float32 sample blocks, in block order.

    Opened read-only: Audacity may have the project open, and a writable
    connection could checkpoint its WAL underneath it.
    """
    uri = f"file:{path.resolve()}?mode=ro"
    with sqlite3.connect(uri, uri=True) as conn:
        rows = conn.execute("SELECT samples FROM sampleblocks ORDER BY blockid").fetchall()
    if not rows:
        raise ValueError(f"{path}: no audio blocks")
    return np.concatenate([np.frombuffer(b, dtype=np.float32) for (b,) in rows])


def load_wav(path: Path) -> tuple[np.ndarray, int]:
    with wave.open(str(path), "rb") as w:
        if w.getsampwidth() != 2:
            raise ValueError(f"{path}: only 16-bit WAV is supported")
        raw = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
        x = raw.reshape(-1, w.getnchannels()).mean(axis=1) / 32768.0
        return x.astype(np.float32), w.getframerate()


# --- Transformation: audio --------------------------------------------------

def to_whisper_input(x: np.ndarray, rate: int) -> np.ndarray:
    """Clip to [-1, 1] and linearly resample to 16 kHz.

    Linear interpolation without a low-pass is adequate here only because a
    throat mic is phone-band at the sensor (>99% of energy below 3.4 kHz).
    An array is passed rather than a file because PyAV 19 breaks
    faster-whisper 1.2.1's file decoding.
    """
    x = np.clip(x, -1.0, 1.0)
    n = int(len(x) * WHISPER_RATE / rate)
    return np.interp(np.linspace(0, len(x) - 1, n), np.arange(len(x)), x).astype(np.float32)


def clip_fraction(x: np.ndarray) -> float:
    return float(np.mean(np.abs(x) >= 0.99))


# --- Business logic: scoring (pure) -----------------------------------------

def normalize(text: str) -> list[str]:
    words = []
    for w in re.findall(r"[a-z']+", text.lower()):
        words.extend(CONTRACTIONS.get(w, w).split())
    return [w.strip("'") for w in words if w.strip("'")]


def align(ref: list[str], hyp: list[str]) -> list[tuple[str, str | None, str | None]]:
    return align_span(ref, hyp)[0]


def align_span(ref: list[str], hyp: list) -> tuple[list, int, int]:
    """Semi-global word alignment: every ref word is aligned, but hyp words
    before the first match and after the last are free (the spoken preamble).

    Levenshtein DP, O(len(ref) * len(hyp)) time and space; both are tens of
    words, so the quadratic table is trivially small.
    Returns (ops, start, end): ops are ("ok"|"sub", ref_w, hyp_w),
    ("del", ref_w, None), ("ins", None, hyp_w); hyp[start:end] is the span used.
    A None in hyp matches nothing: that is how score() masks claimed words.
    """
    n, m = len(ref), len(hyp)
    # d[i][j]: cost of aligning ref[:i] ending at hyp[:j]; row 0 is free (leading hyp skipped).
    d = np.zeros((n + 1, m + 1), dtype=int)
    d[1:, 0] = np.arange(1, n + 1)
    for i in range(1, n + 1):
        for j in range(1, m + 1):
            d[i, j] = min(
                d[i - 1, j - 1] + (ref[i - 1] != hyp[j - 1]),
                d[i - 1, j] + 1,  # deletion
                d[i, j - 1] + 1,  # insertion
            )
    # Trailing hyp is free. On a tie, end as late as possible, so a word the
    # speaker inserted mid-read is counted rather than silently skipped.
    j = end = m - int(np.argmin(d[n][::-1]))
    i, ops = n, []
    # Tie order: exact match, then insertion, then substitution, then deletion.
    # Without it, free leading hyp lets "a c" vs "a b c" read as a→b, c
    # instead of a, +b, c: same cost, wrong story.
    while i > 0:
        if j > 0 and ref[i - 1] == hyp[j - 1] and d[i, j] == d[i - 1, j - 1]:
            ops.append(("ok", ref[i - 1], hyp[j - 1]))
            i, j = i - 1, j - 1
        elif j > 0 and d[i, j] == d[i, j - 1] + 1:
            ops.append(("ins", None, hyp[j - 1]))
            j -= 1
        elif j > 0 and d[i, j] == d[i - 1, j - 1] + 1:
            ops.append(("sub", ref[i - 1], hyp[j - 1]))
            i, j = i - 1, j - 1
        elif d[i, j] == d[i - 1, j] + 1:
            ops.append(("del", ref[i - 1], None))
            i -= 1
        else:
            ops.append(("ins", None, hyp[j - 1]))
            j -= 1
    return ops[::-1], j, end


def score(sentences: list[str], transcript: str) -> dict:
    """Word error rate overall and per reference sentence.

    Sentences are matched anywhere in the transcript, so reading order and
    spoken asides ("I've messed up the order there") are not counted: they
    are reader events, not mic errors. Each match claims its span
    exclusively, best match first, so a sentence that was never read cannot
    borrow common words ("is", "a") from the others and look half-heard.
    The cost: stray words between sentences are not counted.
    Greedy best-first, O(S^2 x words^2) for S sentences; trivial at 10 x ~100.
    """
    hyp: list = normalize(transcript)
    refs = [normalize(t) for t in sentences]
    results: dict[int, dict] = {}
    while len(results) < len(refs):
        best = None
        for k, sent in enumerate(refs):
            if k in results:
                continue
            ops, a, b = align_span(sent, hyp)
            errors = sum(op[0] != "ok" for op in ops)
            if best is None or errors / len(sent) < best[0]:
                best = (errors / len(sent), k, ops, a, b, errors)
        wer, k, ops, a, b, errors = best
        results[k] = {"ref": refs[k], "ops": ops, "errors": errors, "wer": wer}
        hyp[a:b] = [None] * (b - a)  # claimed

    per_sentence = [results[k] for k in range(len(refs))]
    words = sum(len(r) for r in refs)
    errors = sum(r["errors"] for r in per_sentence)
    # Whatever no sentence claimed: the spoken label, asides, and anything the room said.
    stray = [w for w in hyp if w is not None]
    return {"wer": errors / words, "errors": errors, "words": words, "sentences": per_sentence, "stray": stray}


# --- Presentation -------------------------------------------------------------

def render_ops(ops) -> str:
    out = []
    for kind, r, h in ops:
        out.append({"ok": r, "sub": f"[{r}→{h}]" if h else f"[-{r}]", "del": f"[-{r}]", "ins": f"[+{h or '·'}]"}[kind])
    return " ".join(out)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("recording", type=Path)
    ap.add_argument("--rate", type=int, default=48000,
                    help="sample rate of an .aup4 project (not stored readably; default 48000, Gretchen's input)")
    ap.add_argument("--list", type=int, default=1, choices=sorted(HARVARD))
    ap.add_argument("--model", default="small")
    args = ap.parse_args(argv)

    if args.recording.suffix == ".wav":
        x, rate = load_wav(args.recording)
    else:
        x, rate = load_aup4(args.recording), args.rate

    from faster_whisper import WhisperModel  # heavy import, deferred past arg errors
    model = WhisperModel(args.model, device="cpu", compute_type="int8")
    segments, _ = model.transcribe(to_whisper_input(x, rate), language="en")
    transcript = " ".join(s.text.strip() for s in segments)

    result = score(HARVARD[args.list], transcript)
    print(f"{args.recording.name} | model {args.model} | {len(x) / rate:.1f}s at {rate} Hz "
          f"| clipped {100 * clip_fraction(x):.2f}%")
    print(f"Transcript: {transcript}\n")
    for n, s in enumerate(result["sentences"], 1):
        print(f"{n:2d}. {s['errors']} err  {render_ops(s['ops'])}")
    print(f"\nWER {100 * result['wer']:.1f}%  ({result['errors']} errors / {result['words']} words)")
    print(f"Stray words (label, asides, room audio): {len(result['stray'])}: {' '.join(result['stray'])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
