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
