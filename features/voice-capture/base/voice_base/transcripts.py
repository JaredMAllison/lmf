"""Transcript entries as Markdown, for their own index, separate from the vault's. Pure."""
from statistics import median

# Whisper's avg_logprob below this marks a line as low confidence. PROVISIONAL, from four bench
# recordings on 2026-09-29. Without VAD (the bench): real speech -0.13 to -0.29, whispered and
# invented text -0.88. Through this service (VAD on) the gap is THIN: normal voice (test 3)
# median -0.55, all lines above -0.6; whispered (test 7) median -0.66, all lines below. Revisit.
LOW_CONFIDENCE = -0.6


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


def _ts(seconds: float, low: bool = False) -> str:
    m, s = divmod(int(seconds), 60)
    return f"{m:02d}:{s:02d}" + (" low" if low else "")


def render(meta, lines, model: str, transcribed_at: str, recorded_start: str, skipped) -> str:
    """One transcript entry. Every value in the frontmatter is validated or generated, never free text.

    lines are (start_s, text, avg_logprob). A line under LOW_CONFIDENCE is marked `low`: whispered
    or murmured audio can come back as fluent invented text, and anything that later reads these
    transcripts must be able to tell.
    """
    media = [list(s) for s in meta.media_playing]
    kept = [(start, text.strip(), lp) for start, text, lp in lines if text.strip()]
    body = "\n".join(f"[{_ts(start, lp < LOW_CONFIDENCE)}] {text}" for start, text, lp in kept)
    med = f"{median(lp for _, _, lp in kept):.2f}" if kept else "null"
    low = sum(1 for _, _, lp in kept if lp < LOW_CONFIDENCE)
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
        f"confidence_median: {med}\n"
        f"confidence_threshold: {LOW_CONFIDENCE}\n"
        f"low_confidence_lines: {low}\n"
        "---\n\n"
        f"{body}\n"
    )
