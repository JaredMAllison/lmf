package lmf.voice.app

import android.media.MediaCodec
import android.media.MediaFormat
import android.media.MediaMuxer
import android.os.SystemClock
import java.io.File
import java.security.MessageDigest
import kotlin.random.Random
import lmf.voice.core.MediaSpans
import lmf.voice.core.MicType
import lmf.voice.core.Orphans
import lmf.voice.core.Mode
import lmf.voice.core.SegmentIds
import lmf.voice.core.SegmentMeta
import lmf.voice.core.SegmentPolicy

/**
 * Writes captured frames as Opus-in-Ogg segments (FR-023): mono, 16 kHz, 24 kbps by default.
 * Audio is written to the phone before any network activity (FR-005).
 *
 * A segment is `<id>.opus.part` while open. Sealing renames it to `<id>.opus` and writes
 * `<id>.json` last; the sync worker only ever sees segments that have both.
 *
 * Called from the capture thread (write) and the agent thread (open, seal, observeMedia),
 * so every method is synchronized.
 */
class OpusSegmentWriter(
    private val dir: File,
    private val bitrate: Int = 24_000,
    /** Called (on the capture thread) if writing fails; the service turns it into Off with an alert. */
    private val onFailure: (String) -> Unit = {},
) {

    private class Open(
        val id: String, val startWallMs: Long, val startMonoMs: Long,
        val mic: MicType, val mode: Mode, val declared: Boolean,
        val codec: MediaCodec, val muxer: MediaMuxer, val part: File,
    ) {
        var track = -1
        var samples = 0L
        lateinit var media: MediaSpans
    }

    private var open: Open? = null
    private var lastMediaPlaying = false

    /**
     * Run once at startup: a crash leaves `<id>.opus.part` (never finalised) or an `<id>.opus`
     * whose metadata was never written. Neither can sync, so move them to `orphans/` and report
     * how many, rather than let them sit unseen. Returns the count.
     */
    @Synchronized
    fun recoverOrphans(): Int {
        val names = dir.list()?.toList() ?: return 0
        val orphans = Orphans.find(names, open?.id) // never the segment being written
        if (orphans.isEmpty()) return 0
        val target = File(dir, "orphans").apply { mkdirs() }
        orphans.forEach { File(dir, it).renameTo(File(target, it)) }
        return orphans.size
    }

    /** The id of the segment being written, or null. */
    val openId: String? @Synchronized get() = open?.id

    /**
     * Start a segment. Throws if this phone has no Opus encoder; the caller treats that as "can't record".
     * [startWallMs]: the wall-clock start the id encodes; an utterance passes its press time.
     * Returns the new segment's id.
     */
    @Synchronized
    fun open(mic: MicType, mode: Mode, declared: Boolean, startWallMs: Long = System.currentTimeMillis()): String {
        check(open == null) { "a segment is already open" }
        dir.mkdirs()
        val start = startWallMs
        val id = SegmentIds.make(start, Random.nextInt())
        val part = File(dir, "$id.opus.part")
        val format = MediaFormat.createAudioFormat(MediaFormat.MIMETYPE_AUDIO_OPUS, SAMPLE_RATE, 1).apply {
            setInteger(MediaFormat.KEY_BIT_RATE, bitrate)
            setInteger(MediaFormat.KEY_PCM_ENCODING, android.media.AudioFormat.ENCODING_PCM_16BIT)
        }
        val codec = MediaCodec.createEncoderByType(MediaFormat.MIMETYPE_AUDIO_OPUS)
        val muxer = try {
            codec.configure(format, null, null, MediaCodec.CONFIGURE_FLAG_ENCODE)
            codec.start()
            MediaMuxer(part.path, MediaMuxer.OutputFormat.MUXER_OUTPUT_OGG)
        } catch (e: Exception) {
            codec.release() // don't leak the encoder if the file can't be opened
            throw e
        }
        open = Open(id, start, SystemClock.elapsedRealtime(), mic, mode, declared, codec, muxer, part)
            .also { it.media = MediaSpans(playingAtStart = lastMediaPlaying) }
        return id
    }

    /** One captured frame. Rolls to a new segment every 5 minutes. */
    @Synchronized
    fun write(frame: ShortArray) {
        val o = open ?: return
        try {
            feed(o, frame, endOfStream = false)
            if (SegmentPolicy.shouldRoll(o.startMonoMs, SystemClock.elapsedRealtime())) {
                seal()
                open(o.mic, o.mode, o.declared)
            }
        } catch (e: Exception) {
            // Never crash the capture thread silently: keep what was written, report, and let the
            // service go Off so the display can't claim a recording that isn't happening (SC-003).
            try { seal() } catch (_: Exception) { open = null }
            onFailure("Recording stopped: writing audio failed (${e.javaClass.simpleName}).")
        }
    }

    /** Record whether another app is playing audio right now (FR-024). */
    @Synchronized
    fun observeMedia(playing: Boolean) {
        lastMediaPlaying = playing
        val o = open ?: return
        o.media.observe(SystemClock.elapsedRealtime() - o.startMonoMs, playing)
    }

    /** Finish the open segment, if any: flush the encoder, finalise the file, write its metadata. */
    @Synchronized
    fun seal() {
        val o = open ?: return
        open = null
        try {
            feed(o, ShortArray(0), endOfStream = true)
        } finally {
            try { o.codec.stop() } finally { o.codec.release() }
            try { if (o.track >= 0) o.muxer.stop() } finally { o.muxer.release() }
        }
        if (o.track < 0) { o.part.delete(); return } // nothing was ever encoded
        val audio = File(dir, "${o.id}.opus")
        check(o.part.renameTo(audio)) { "could not seal ${o.id}" }
        val endWall = o.startWallMs + o.samples * 1000 / SAMPLE_RATE
        val meta = SegmentMeta(
            id = o.id, startMs = o.startWallMs, endMs = endWall, mic = o.mic, declared = o.declared,
            mode = o.mode, bitrate = bitrate, mediaPlaying = o.media.finish(endWall - o.startWallMs),
            sha256 = sha256(audio),
        )
        val tmp = File(dir, "${o.id}.json.tmp")
        tmp.writeText(meta.toJson())
        check(tmp.renameTo(File(dir, "${o.id}.json"))) { "could not write metadata for ${o.id}" }
    }

    private fun feed(o: Open, frame: ShortArray, endOfStream: Boolean) {
        // The writer never drops a frame (FR-021): wait for an input buffer, draining encoded
        // output while waiting so the encoder can free one.
        var index = o.codec.dequeueInputBuffer(TIMEOUT_US)
        while (index < 0) {
            drain(o, untilEndOfStream = false)
            index = o.codec.dequeueInputBuffer(TIMEOUT_US)
        }
        run {
            val buf = o.codec.getInputBuffer(index)!!
            buf.clear()
            val bytes = java.nio.ByteBuffer.allocate(frame.size * 2).order(java.nio.ByteOrder.LITTLE_ENDIAN)
            bytes.asShortBuffer().put(frame)
            buf.put(bytes)
            val ptsUs = o.samples * 1_000_000 / SAMPLE_RATE
            o.samples += frame.size
            val flags = if (endOfStream) MediaCodec.BUFFER_FLAG_END_OF_STREAM else 0
            o.codec.queueInputBuffer(index, 0, frame.size * 2, ptsUs, flags)
        }
        drain(o, untilEndOfStream = endOfStream)
    }

    private fun drain(o: Open, untilEndOfStream: Boolean) {
        val info = MediaCodec.BufferInfo()
        while (true) {
            val out = o.codec.dequeueOutputBuffer(info, if (untilEndOfStream) TIMEOUT_US else 0)
            when {
                out == MediaCodec.INFO_OUTPUT_FORMAT_CHANGED -> {
                    o.track = o.muxer.addTrack(o.codec.outputFormat)
                    o.muxer.start()
                }
                out >= 0 -> {
                    val isConfig = info.flags and MediaCodec.BUFFER_FLAG_CODEC_CONFIG != 0
                    if (!isConfig && info.size > 0 && o.track >= 0) {
                        o.muxer.writeSampleData(o.track, o.codec.getOutputBuffer(out)!!, info)
                    }
                    o.codec.releaseOutputBuffer(out, false)
                    if (info.flags and MediaCodec.BUFFER_FLAG_END_OF_STREAM != 0) return
                }
                out == MediaCodec.INFO_TRY_AGAIN_LATER -> if (!untilEndOfStream) return
            }
        }
    }

    private fun sha256(file: File): String {
        val md = MessageDigest.getInstance("SHA-256")
        file.inputStream().use { input ->
            val buf = ByteArray(64 * 1024)
            while (true) { val n = input.read(buf); if (n < 0) break; md.update(buf, 0, n) }
        }
        return md.digest().joinToString("") { "%02x".format(it) }
    }

    private companion object {
        const val SAMPLE_RATE = 16_000
        const val TIMEOUT_US = 10_000L
    }
}
