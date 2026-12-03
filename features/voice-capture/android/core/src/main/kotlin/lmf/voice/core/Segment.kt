package lmf.voice.core

import java.time.Instant
import java.time.ZoneOffset
import java.time.format.DateTimeFormatter

/**
 * One segment's metadata: the phone half of the wire contract the base validates
 * (base/voice_base/segments.py). Pure: no clocks, no files.
 */
data class SegmentMeta(
    val id: String,
    val startMs: Long, // wall-clock epoch ms; the id encodes it
    val endMs: Long,
    val mic: MicType,
    val declared: Boolean,
    val mode: Mode,
    val bitrate: Int,
    val mediaPlaying: List<Pair<Long, Long>>, // offsets from the start, ms
    val sha256: String,
) {
    /** The JSON the base accepts. Every value is an enum, a number or validated hex, so no escaping is needed. */
    fun toJson(): String {
        val spans = mediaPlaying.joinToString(", ") { "[${it.first}, ${it.second}]" }
        return """{"schema": 1, "id": "$id", "start_ms": $startMs, "end_ms": $endMs, """ +
            """"mic": "${mic.name.lowercase()}", "declared": $declared, "mode": "${mode.name.lowercase()}", """ +
            """"codec": "opus", "sample_rate": 16000, "bitrate": $bitrate, "media_playing": [$spans], "sha256": "$sha256"}"""
    }
}

object SegmentIds {
    private val STAMP = DateTimeFormatter.ofPattern("yyyyMMdd'T'HHmmss'Z'").withZone(ZoneOffset.UTC)

    /** YYYYMMDDTHHMMSSZ-<8 hex>. The timestamp must equal startMs in UTC; the base refuses a mismatch. */
    fun make(startMs: Long, random: Int): String =
        STAMP.format(Instant.ofEpochMilli(startMs)) + "-" + "%08x".format(random)
}

/**
 * Spans during which another app was playing audio (FR-024), from periodic observations.
 * Passive never takes audio focus (FR-025), so this polls instead of listening for focus loss.
 */
class MediaSpans(playingAtStart: Boolean = false) {
    private val spans = mutableListOf<Pair<Long, Long>>()
    // Media already playing when a segment opens (e.g. across a roll) is labelled from offset 0.
    private var openSince: Long? = if (playingAtStart) 0L else null

    fun observe(offsetMs: Long, playing: Boolean) {
        val open = openSince
        if (playing && open == null) openSince = offsetMs
        if (!playing && open != null) { spans += open to offsetMs; openSince = null }
    }

    /**
     * Close any open span at the segment's end and return them all, clamped to [0, endOffsetMs].
     * Offsets come from the monotonic clock but the end from the sample count, which lags it by
     * the recorder's start latency; unclamped, a span could end before it starts, and the base
     * refuses the whole segment for that.
     */
    fun finish(endOffsetMs: Long): List<Pair<Long, Long>> {
        openSince?.let { spans += it to endOffsetMs; openSince = null }
        return spans.map { (s, e) ->
            val end = e.coerceIn(0, endOffsetMs)
            s.coerceIn(0, end) to end
        }
    }
}

/** Files a crash can leave in the segment folder, which can never sync. */
object Orphans {
    /**
     * From the folder's file names, the ones that are crash leftovers: an unfinished `.opus.part`,
     * a half-written `.json.tmp`, or `.opus` audio with no metadata. The segment being written
     * right now ([openId]) is never one of them.
     */
    fun find(names: List<String>, openId: String?): List<String> {
        val set = names.toSet()
        return names.filter { n ->
            val id = n.substringBefore('.')
            id != openId && (n.endsWith(".opus.part") || n.endsWith(".json.tmp") ||
                (n.endsWith(".opus") && "$id.json" !in set))
        }.sorted()
    }
}

/** When a running segment is sealed and a new one opened: every 5 minutes (a crash loses at most that). */
object SegmentPolicy {
    const val MAX_SEGMENT_MS = 5 * 60_000L
    fun shouldRoll(segmentStartMonoMs: Long, nowMonoMs: Long) = nowMonoMs - segmentStartMonoMs >= MAX_SEGMENT_MS
}

/** What to do with a local segment after one sync attempt (FR-006). */
sealed interface SyncDecision {
    /** The base confirmed receipt: the local copy may go. */
    data object Delete : SyncDecision
    /** Transient: try again later, keep everything. */
    data object Retry : SyncDecision
    /** The base refused it and retrying won't help: keep it, stop retrying, tell the operator. */
    data class Quarantine(val reason: String) : SyncDecision
}

object SyncRules {
    /**
     * audio/meta: HTTP status of each PUT (null = no response). received: the receipt, or null if
     * it wasn't reached. Only a receipt of true ever allows deletion.
     */
    fun decide(audio: Int?, meta: Int?, received: Boolean?): SyncDecision = when {
        audio == 409 || meta == 409 -> SyncDecision.Quarantine("the base already holds different content for this id")
        audio == 400 || meta == 400 -> SyncDecision.Quarantine("the base refused this segment as invalid")
        audio == 401 || meta == 401 -> SyncDecision.Retry // token problem: fixable, never lose audio over it
        received == true -> SyncDecision.Delete
        else -> SyncDecision.Retry
    }
}
