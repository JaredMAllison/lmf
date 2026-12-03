# Voice Capture Stage 0, Plan 4: Segments and Sync — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The phone keeps the audio: it encodes captured frames as 5-minute Opus segments with metadata, syncs them to the base, and deletes its copy only after the base confirms receipt.

**Architecture:** Pure pieces go in the core: segment ids, the metadata encoder, media-playing spans, the roll policy, and the sync decision table. The Android layer gets two classes. `OpusSegmentWriter` feeds MediaCodec's Opus encoder into MediaMuxer's Ogg output, and is the `FrameTee`'s privileged writer. `SegmentSync` puts audio and metadata to the base and deletes on `"received": true`. A **shared contract fixture** is checked by the phone's Kotlin tests (produce it byte for byte) and by the base's Python tests (accept it), so the two sides cannot drift.

**Tech Stack:** Kotlin 2.4.0 / AGP 9.4.1, `MediaCodec` (Opus encoder, API 29+) and `MediaMuxer.MUXER_OUTPUT_OGG` (API 29+), within minSdk 31. Python `unittest` on the base. No new dependencies.

**Spec:** `specs/004-voice-capture-stage0/spec.md`

**Built before writing:** core 52 tests passing (5 new), the base contract test passing, the debug APK building (2.9 MB), and lint clean. Review before writing found two defects, fixed here. **The writer dropped a frame** whenever the encoder had no free input buffer within 10 ms, which broke FR-021; it now waits, draining output. **A crash left unfinished files** that never synced and were never reported; they are now moved to `orphans/` at startup, with an alert. **Nothing here has run on a phone**: the A16 is mid-way through SC-005, and installing would kill the agent. Task 3 is the on-device verification, after that run.

## Scope

**In:** FR-005 (saved on the phone before any network activity), FR-006 (sync; delete only on receipt), FR-023 (Opus, mono, 16 kHz, 24 kbps, bitrate recorded), FR-024 (`media_playing` spans), FR-025 (Passive never takes audio focus: media is polled), SC-001 (every synced segment gets a transcript, via plan 2), SC-002 (nothing lost across a disconnect).

**Out:** tiering and encryption at rest on the backup tier, and Whisper's confidence score in transcripts (plan 4b, base side); `declared` segments (Active, plan 7). Here `declared` is always `false`.

## Global Constraints

- "Audio MUST be saved on the phone at capture time, before any network activity" (FR-005).
- "Audio MUST sync to the base when the base is reachable, and MUST NOT be removed from the phone until the base has confirmed receipt." (FR-006)
- "Audio MUST be encoded as Opus, mono, 16 kHz, at a configured bitrate defaulting to 24 kbps. The bitrate MUST be recorded on the segment." (FR-023)
- "The segment writer MUST be privileged: … frames to the writer are not [dropped]." (FR-021)
- "Passive capture MUST NOT request audio focus." (FR-025)
- Segment ids are `YYYYMMDDTHHMMSSZ-<8 hex>` and must encode `start_ms` in UTC; the base refuses a mismatch.
- **Segment length: 5 minutes** (decided here, not in any ADR): it bounds a crash's loss to 5 minutes and keeps the files to about 200 a day.

## Review Focus

1. **The encoder has no free input buffer.** Expected: the writer waits; no frame is dropped (FR-021). → Task 2, `feed()`. Can only be exercised on a device (Task 3, step 4 compares duration with wall time).
2. **A crash mid-segment.** Expected: the `.part` is kept and reported, not silently stranded. → Task 2, `recoverOrphans()`; Task 3, step 6.
3. **The base refuses a segment (409 or 400).** Expected: it is kept, moved to `quarantine/`, and reported; it is never deleted and never retried forever. → Task 1, `only a confirmed receipt allows deletion`.
4. **A lost reply after a successful upload.** Expected: the resend gets 200 "same", and the receipt still allows deletion. → Task 1 (`decide(200, 200, true)`), with plan 2's idempotent store.
5. **Ogg from Android's muxer on the base.** Expected: PyAV decodes it. Not verifiable off-device. → Task 3, step 3.

---

### Task 1: The segment contract in the core, and the shared fixture

**Files:**
- Create: `specs/004-voice-capture-stage0/contracts/segment-meta.example.json`
- Create: `features/voice-capture/android/core/src/main/kotlin/lmf/voice/core/Segment.kt`
- Test: `features/voice-capture/android/core/src/test/kotlin/lmf/voice/core/SegmentTest.kt`
- Test: `features/voice-capture/base/tests/test_contract.py`

**Interfaces:**
- Consumes: `MicType`, `Mode` (plan 1); `parse_meta` (plan 2).
- Produces: `data class SegmentMeta(...) { fun toJson(): String }`; `object SegmentIds { fun make(startMs, random): String }`; `class MediaSpans { observe(offsetMs, playing); finish(endOffsetMs) }`; `object SegmentPolicy { MAX_SEGMENT_MS; shouldRoll(startMono, nowMono) }`; `sealed interface SyncDecision` (`Delete`, `Retry`, `Quarantine(reason)`); `object SyncRules { decide(audio: Int?, meta: Int?, received: Boolean?) }`.

- [ ] **Step 1: Write the fixture and the failing tests**

Create `specs/004-voice-capture-stage0/contracts/segment-meta.example.json`:

```json
{"schema": 1, "id": "20260929T140000Z-0a1b2c3d", "start_ms": 1790690400000, "end_ms": 1790690700000, "mic": "throat", "declared": false, "mode": "passive", "codec": "opus", "sample_rate": 16000, "bitrate": 24000, "media_playing": [[0, 5000], [120000, 180000]], "sha256": "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08"}
```

Create `features/voice-capture/android/core/src/test/kotlin/lmf/voice/core/SegmentTest.kt`:

```kotlin
package lmf.voice.core

import java.io.File
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

class SegmentTest {
    @Test fun `metadata matches the shared contract fixture byte for byte`() {
        // The base's tests validate the same file, so the two sides can't drift apart.
        val fixture = File("../../../../specs/004-voice-capture-stage0/contracts/segment-meta.example.json").readText().trim()
        val meta = SegmentMeta(
            id = "20260929T140000Z-0a1b2c3d", startMs = 1_790_690_400_000, endMs = 1_790_690_700_000,
            mic = MicType.THROAT, declared = false, mode = Mode.PASSIVE, bitrate = 24_000,
            mediaPlaying = listOf(0L to 5_000L, 120_000L to 180_000L),
            sha256 = "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
        )
        assertEquals(fixture, meta.toJson())
    }

    @Test fun `the id carries the start time in UTC`() {
        assertEquals("20260929T140000Z-0a1b2c3d", SegmentIds.make(1_790_690_400_000, 0x0a1b2c3d))
        assertTrue(SegmentIds.make(1_790_690_400_999, -1).endsWith("-ffffffff"))
    }

    @Test fun `media spans close when playback stops and at the end`() {
        val m = MediaSpans()
        m.observe(0, true); m.observe(5_000, false); m.observe(10_000, false); m.observe(120_000, true)
        assertEquals(listOf(0L to 5_000L, 120_000L to 300_000L), m.finish(300_000))
    }

    @Test fun `segments roll every five minutes`() {
        assertEquals(false, SegmentPolicy.shouldRoll(0, 299_999))
        assertEquals(true, SegmentPolicy.shouldRoll(0, 300_000))
    }

    @Test fun `only a confirmed receipt allows deletion`() {
        // FR-006. Everything else keeps the audio.
        assertEquals(SyncDecision.Delete, SyncRules.decide(201, 201, true))
        assertEquals(SyncDecision.Delete, SyncRules.decide(200, 200, true)) // a resend after a lost reply
        assertEquals(SyncDecision.Retry, SyncRules.decide(201, 201, false))
        assertEquals(SyncDecision.Retry, SyncRules.decide(null, null, null)) // base unreachable
        assertEquals(SyncDecision.Retry, SyncRules.decide(401, null, null))
        assertTrue(SyncRules.decide(409, null, null) is SyncDecision.Quarantine)
        assertTrue(SyncRules.decide(201, 400, null) is SyncDecision.Quarantine)
    }
}
```

Create `features/voice-capture/base/tests/test_contract.py`:

```python
"""The phone's segment metadata, as a shared fixture. The phone's Kotlin tests produce it byte
for byte, and this test proves the base accepts it, so the two sides can't drift apart."""
import json
import unittest
from pathlib import Path

from voice_base.segments import parse_meta

FIXTURE = Path(__file__).resolve().parents[4] / "specs/004-voice-capture-stage0/contracts/segment-meta.example.json"


class Contract(unittest.TestCase):
    def test_the_base_accepts_the_phones_metadata(self):
        meta = parse_meta(json.loads(FIXTURE.read_text()))
        self.assertEqual(meta.id, "20260929T140000Z-0a1b2c3d")
        self.assertEqual(meta.media_playing, ((0, 5000), (120000, 180000)))
```

- [ ] **Step 2: Run them**

Run: `JAVA_HOME=$HOME/.local/opt/jdk-17.0.20.1+1 ANDROID_HOME=$HOME/Android/sdk $HOME/.local/opt/gradle-9.7.1/bin/gradle -p features/voice-capture/android --console=plain :core:test --tests 'lmf.voice.core.SegmentTest'`
Expected: compilation fails with `Unresolved reference 'SegmentMeta'`.

Run: `cd features/voice-capture/base && ~/.venvs/whisper/bin/python -m unittest tests.test_contract -v`
Expected: **passes already.** The base from plan 2 accepts the fixture. That is the point: the fixture is written against the existing contract, and this task makes the phone produce it.

- [ ] **Step 3: Write the implementation**

Create `features/voice-capture/android/core/src/main/kotlin/lmf/voice/core/Segment.kt`:

```kotlin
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
class MediaSpans {
    private val spans = mutableListOf<Pair<Long, Long>>()
    private var openSince: Long? = null

    fun observe(offsetMs: Long, playing: Boolean) {
        val open = openSince
        if (playing && open == null) openSince = offsetMs
        if (!playing && open != null) { spans += open to offsetMs; openSince = null }
    }

    /** Close any open span at the segment's end and return them all. */
    fun finish(endOffsetMs: Long): List<Pair<Long, Long>> {
        openSince?.let { spans += it to endOffsetMs; openSince = null }
        return spans.toList()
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
```

- [ ] **Step 4: Run both suites**

Run: `JAVA_HOME=$HOME/.local/opt/jdk-17.0.20.1+1 ANDROID_HOME=$HOME/Android/sdk $HOME/.local/opt/gradle-9.7.1/bin/gradle -p features/voice-capture/android --console=plain :core:test --rerun`
Expected: 52 tests, 0 failures.

Run: `cd features/voice-capture/base && ~/.venvs/whisper/bin/python -m unittest discover -s tests -t .`
Expected: `OK`, 42 tests.

- [ ] **Step 5: Commit**

```bash
git add specs/004-voice-capture-stage0/contracts/segment-meta.example.json features/voice-capture/android/core/src/main/kotlin/lmf/voice/core/Segment.kt features/voice-capture/android/core/src/test/kotlin/lmf/voice/core/SegmentTest.kt features/voice-capture/base/tests/test_contract.py
git commit -m "feat(voice-capture): segment contract in the core, locked by a shared fixture

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01YK4Hi3cmZm4ZLpE4ddGMTG"
```

---

### Task 2: The Opus writer, the sync worker, and the wiring

**Files:**
- Create: `features/voice-capture/android/app/src/main/kotlin/lmf/voice/app/OpusSegmentWriter.kt`
- Create: `features/voice-capture/android/app/src/main/kotlin/lmf/voice/app/SegmentSync.kt`
- Modify: `features/voice-capture/android/app/src/main/kotlin/lmf/voice/app/CaptureService.kt` (full replacement below)

**Interfaces:**
- Consumes: Task 1; `FrameTee` (plan 1); `CaptureService` and `Prefs` (plan 3); the base's `PUT /segments/<id>/audio|meta` and `GET /segments/<id>` (plan 2).
- Produces: `OpusSegmentWriter(dir, bitrate = 24_000)` with `open(mic, mode, declared)`, `write(frame)`, `observeMedia(playing)`, `seal()`, `recoverOrphans()`; `SegmentSync(dir, baseUrl, token)` with `runOnce(onQuarantine)`, `pendingCount()`. The segments live at `filesDir/segments/`, which plan 3's backup rules already exclude.

These classes wrap Android media APIs that do not run on the JVM, so this task's gate is the compiler and lint. Their behaviour is verified on the device in Task 3.

- [ ] **Step 1: Write the files**

Create `features/voice-capture/android/app/src/main/kotlin/lmf/voice/app/OpusSegmentWriter.kt`:

```kotlin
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
class OpusSegmentWriter(private val dir: File, private val bitrate: Int = 24_000) {

    private class Open(
        val id: String, val startWallMs: Long, val startMonoMs: Long,
        val mic: MicType, val mode: Mode, val declared: Boolean,
        val codec: MediaCodec, val muxer: MediaMuxer, val part: File,
    ) {
        var track = -1
        var samples = 0L
        val media = MediaSpans()
    }

    private var open: Open? = null

    /**
     * Run once at startup: a crash leaves `<id>.opus.part` (never finalised) or an `<id>.opus`
     * whose metadata was never written. Neither can sync, so move them to `orphans/` and report
     * how many, rather than let them sit unseen. Returns the count.
     */
    @Synchronized
    fun recoverOrphans(): Int {
        val files = dir.listFiles() ?: return 0
        val orphans = files.filter { f ->
            f.name.endsWith(".opus.part") || f.name.endsWith(".json.tmp") ||
                (f.name.endsWith(".opus") && !File(dir, f.name.removeSuffix(".opus") + ".json").exists())
        }
        if (orphans.isEmpty()) return 0
        val target = File(dir, "orphans").apply { mkdirs() }
        orphans.forEach { it.renameTo(File(target, it.name)) }
        return orphans.size
    }

    /** Start a segment. Throws if this phone has no Opus encoder; the caller treats that as "can't record". */
    @Synchronized
    fun open(mic: MicType, mode: Mode, declared: Boolean) {
        check(open == null) { "a segment is already open" }
        dir.mkdirs()
        val start = System.currentTimeMillis()
        val id = SegmentIds.make(start, Random.nextInt())
        val part = File(dir, "$id.opus.part")
        val format = MediaFormat.createAudioFormat(MediaFormat.MIMETYPE_AUDIO_OPUS, SAMPLE_RATE, 1).apply {
            setInteger(MediaFormat.KEY_BIT_RATE, bitrate)
            setInteger(MediaFormat.KEY_PCM_ENCODING, android.media.AudioFormat.ENCODING_PCM_16BIT)
        }
        val codec = MediaCodec.createEncoderByType(MediaFormat.MIMETYPE_AUDIO_OPUS)
        codec.configure(format, null, null, MediaCodec.CONFIGURE_FLAG_ENCODE)
        codec.start()
        val muxer = MediaMuxer(part.path, MediaMuxer.OutputFormat.MUXER_OUTPUT_OGG)
        open = Open(id, start, SystemClock.elapsedRealtime(), mic, mode, declared, codec, muxer, part)
    }

    /** One captured frame. Rolls to a new segment every 5 minutes. */
    @Synchronized
    fun write(frame: ShortArray) {
        val o = open ?: return
        feed(o, frame, endOfStream = false)
        if (SegmentPolicy.shouldRoll(o.startMonoMs, SystemClock.elapsedRealtime())) {
            seal()
            open(o.mic, o.mode, o.declared)
        }
    }

    /** Record whether another app is playing audio right now (FR-024). */
    @Synchronized
    fun observeMedia(playing: Boolean) {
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
            o.codec.stop(); o.codec.release()
            if (o.track >= 0) o.muxer.stop()
            o.muxer.release()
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
```

Create `features/voice-capture/android/app/src/main/kotlin/lmf/voice/app/SegmentSync.kt`:

```kotlin
package lmf.voice.app

import java.io.File
import java.net.HttpURLConnection
import java.net.URL
import lmf.voice.core.SyncDecision
import lmf.voice.core.SyncRules

/**
 * Moves sealed segments to the base (FR-006). A local copy is deleted only after the base says
 * `"received": true`; anything else keeps it. Blocking; run on the network executor.
 */
class SegmentSync(private val dir: File, private val baseUrl: () -> String, private val token: () -> String) {

    /** Returns the number of segments the base confirmed (and that were deleted here). */
    fun runOnce(onQuarantine: (String, String) -> Unit): Int {
        val base = baseUrl().ifEmpty { return 0 }
        var confirmed = 0
        val sealed = dir.listFiles { f -> f.name.endsWith(".json") }?.sortedBy { it.name } ?: return 0
        for (json in sealed) {
            val id = json.name.removeSuffix(".json")
            val audio = File(dir, "$id.opus")
            if (!audio.exists()) continue
            val sha = Regex("\"sha256\": \"([0-9a-f]{64})\"").find(json.readText())?.groupValues?.get(1) ?: continue
            val audioCode = put("$base/segments/$id/audio", audio.readBytes(), sha)
            val metaCode = if (audioCode in 200..299) put("$base/segments/$id/meta", json.readBytes(), null) else null
            val received = if (metaCode in 200..299) receipt("$base/segments/$id") else null
            when (val d = SyncRules.decide(audioCode, metaCode, received)) {
                SyncDecision.Delete -> { audio.delete(); json.delete(); confirmed++ }
                SyncDecision.Retry -> if (audioCode == null) return confirmed // base unreachable: stop this pass
                is SyncDecision.Quarantine -> {
                    val q = File(dir, "quarantine").apply { mkdirs() }
                    audio.renameTo(File(q, audio.name)); json.renameTo(File(q, json.name))
                    onQuarantine(id, d.reason)
                }
            }
        }
        return confirmed
    }

    fun pendingCount(): Int = dir.listFiles { f -> f.name.endsWith(".json") }?.size ?: 0

    private fun put(url: String, body: ByteArray, sha: String?): Int? = try {
        val c = URL(url).openConnection() as HttpURLConnection
        c.requestMethod = "PUT"; c.doOutput = true
        c.connectTimeout = 5_000; c.readTimeout = 30_000
        c.setFixedLengthStreamingMode(body.size)
        c.setRequestProperty("Authorization", "Bearer ${token()}")
        if (sha != null) c.setRequestProperty("X-Sha256", sha)
        c.outputStream.use { it.write(body) }
        c.responseCode.also { c.disconnect() }
    } catch (e: Exception) { null }

    private fun receipt(url: String): Boolean? = try {
        val c = URL(url).openConnection() as HttpURLConnection
        c.connectTimeout = 5_000; c.readTimeout = 10_000
        c.setRequestProperty("Authorization", "Bearer ${token()}")
        val ok = c.responseCode == 200 && c.inputStream.bufferedReader().readText().contains("\"received\": true")
        c.disconnect(); ok
    } catch (e: Exception) { null }
}
```

Replace `features/voice-capture/android/app/src/main/kotlin/lmf/voice/app/CaptureService.kt` with:

```kotlin
package lmf.voice.app

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.media.AudioDeviceInfo
import android.media.AudioFormat
import android.media.AudioManager
import android.media.AudioRecord
import android.media.MediaRecorder
import android.net.ConnectivityManager
import android.os.Handler
import android.os.HandlerThread
import android.os.IBinder
import android.os.PowerManager
import android.os.SystemClock
import android.service.quicksettings.TileService
import java.util.concurrent.Executors
import java.io.File
import lmf.voice.core.AgentController
import lmf.voice.core.Effect
import lmf.voice.core.EffectSink
import lmf.voice.core.FrameTee
import lmf.voice.core.HomeTracker
import lmf.voice.core.Mode
import lmf.voice.core.ModeDisplay
import lmf.voice.core.ModeState

/**
 * The capture agent. A microphone-type foreground service that owns the mode machine on one
 * thread. It runs while Off too, so liveness and the mode display keep working, but it only
 * opens the mic while a mode is recording.
 */
class CaptureService : Service(), EffectSink {

    companion object {
        const val ACTION_START = "lmf.voice.START"
        const val ACTION_TOGGLE = "lmf.voice.TOGGLE"
        const val ACTION_STOP = "lmf.voice.STOP"
        private const val NOTE_ONGOING = 1
        private const val NOTE_ALERT = 2
        private const val TICK_MS = 5_000L
        private const val PROBE_MS = 10_000L
        private const val LIVENESS_MS = 60_000L
        private const val SYNC_MS = 30_000L
        private const val SAMPLE_RATE = 16_000
        private const val FRAME_SAMPLES = 320 // 20 ms
        private const val MIN_FREE_BYTES = 200L * 1024 * 1024
        private const val WAKE_LEASE_MS = 10 * 60_000L

        /** What the tile shows. Written on the agent thread, read by the tile. */
        @Volatile var current: ModeState? = null
            private set

        fun send(context: Context, action: String) {
            context.startService(Intent(context, CaptureService::class.java).setAction(action))
        }
    }

    private lateinit var thread: HandlerThread
    private lateinit var agent: Handler
    private val net = Executors.newSingleThreadExecutor()
    private lateinit var controller: AgentController
    private lateinit var prefs: Prefs
    private lateinit var client: BaseClient
    private lateinit var wakeLock: PowerManager.WakeLock
    private var tee: FrameTee? = null
    private var captureThread: Thread? = null
    private lateinit var writer: OpusSegmentWriter
    private lateinit var sync: SegmentSync

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        prefs = Prefs(this)
        client = BaseClient(getSystemService(ConnectivityManager::class.java), { prefs.baseUrl }, { prefs.token })
        val segments = File(filesDir, "segments")
        writer = OpusSegmentWriter(segments)
        sync = SegmentSync(segments, { prefs.baseUrl }, { prefs.token })
        wakeLock = getSystemService(PowerManager::class.java)
            .newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "lmf.voice:capture")
            .apply { setReferenceCounted(false) }
        val nm = getSystemService(NotificationManager::class.java)
        nm.createNotificationChannel(NotificationChannel("mode", "Recording mode", NotificationManager.IMPORTANCE_LOW))
        nm.createNotificationChannel(NotificationChannel("alerts", "Mode changes", NotificationManager.IMPORTANCE_HIGH))
        thread = HandlerThread("voice-agent").also { it.start() }
        agent = Handler(thread.looper)
        agent.post { controller = AgentController({ prefs.config() }, HomeTracker(), this, now()) }
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        when (intent?.action) {
            ACTION_START -> {
                startForeground(NOTE_ONGOING, ongoing("Voice: Off", "Starting."),
                    ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE)
                agent.post { controller.let { stateChanged(it.state, it.atHome(now())) } }
                agent.post {
                    val n = writer.recoverOrphans()
                    if (n > 0) alert("$n unfinished segment file(s) from an earlier crash were kept aside on the phone.")
                }
                agent.post(tickLoop)
                agent.post(probeLoop)
                agent.post(livenessLoop)
                agent.post(syncLoop)
            }
            ACTION_TOGGLE -> agent.post { controller.toggle(now()) }
            ACTION_STOP -> agent.post {
                if (controller.state.mode != Mode.OFF) controller.select(Mode.OFF, now())
                stopForeground(STOP_FOREGROUND_REMOVE)
                stopSelf()
            }
        }
        // Not STICKY: if the system kills the agent it must not come back recording (FR-012).
        return START_NOT_STICKY
    }

    override fun onDestroy() {
        agent.removeCallbacksAndMessages(null)
        stopCapture()
        if (wakeLock.isHeld) wakeLock.release()
        current = null
        TileService.requestListeningState(this, android.content.ComponentName(this, ModeTileService::class.java))
        thread.quitSafely()
        net.shutdownNow()
        super.onDestroy()
    }

    private fun now() = SystemClock.elapsedRealtime() // monotonic, per HomeTracker's contract

    private val tickLoop = object : Runnable {
        override fun run() {
            controller.tick(now(), storageOk = filesDir.usableSpace > MIN_FREE_BYTES)
            val playing = getSystemService(AudioManager::class.java).activePlaybackConfigurations.isNotEmpty()
            writer.observeMedia(playing) // FR-024, polled: Passive never takes audio focus (FR-025)
            // While recording, keep the CPU awake on a renewed lease rather than an open-ended
            // hold, so a crash can't pin it awake forever.
            if (controller.state.mode != Mode.OFF) wakeLock.acquire(WAKE_LEASE_MS)
            agent.postDelayed(this, TICK_MS)
        }
    }

    private val probeLoop = object : Runnable {
        override fun run() {
            net.execute {
                val p = client.probe()
                val at = now()
                agent.post { controller.probeResult(p.answered, p.viaVpn, at) }
            }
            agent.postDelayed(this, PROBE_MS)
        }
    }

    private val syncLoop = object : Runnable {
        override fun run() {
            net.execute { sync.runOnce { id, reason -> agent.post { alert("Segment $id kept on the phone: $reason") } } }
            agent.postDelayed(this, SYNC_MS)
        }
    }

    private val livenessLoop = object : Runnable {
        override fun run() {
            val mode = controller.state.mode.name.lowercase()
            net.execute { client.liveness(mode) }
            agent.postDelayed(this, LIVENESS_MS)
        }
    }

    // --- EffectSink: runs on the agent thread -------------------------------------------------

    override fun perform(effect: Effect) {
        when (effect) {
            // If the mic can't open, the mode must not keep claiming to record (SC-003). Posted,
            // not called, because we are inside the controller's effect loop.
            is Effect.StartCapture -> if (!startCapture()) agent.post { controller.select(Mode.OFF, now()) }
            Effect.StopCapture -> stopCapture()
            Effect.SealSegment -> writer.seal() // always after StopCapture, so the capture thread is gone
            Effect.RevokeIdentity, Effect.PromptDeclare -> {} // plan 5: device watch
            is Effect.Announce -> alert(effect.cause.message)
            is Effect.Refused -> alert(effect.message)
        }
    }

    override fun stateChanged(state: ModeState, atHome: Boolean) {
        current = state
        val nm = getSystemService(NotificationManager::class.java)
        nm.notify(NOTE_ONGOING, ongoing(ModeDisplay.title(state), ModeDisplay.detail(state, atHome)))
        TileService.requestListeningState(this, android.content.ComponentName(this, ModeTileService::class.java))
    }

    // --- Capture --------------------------------------------------------------------------------

    /** Open the mic and start the capture thread. False if the mic could not be opened. */
    private fun startCapture(): Boolean {
        val state = controller.state
        try {
            writer.open(state.mic, state.mode, declared = false)
        } catch (e: Exception) {
            alert("Can't record: this phone has no usable Opus encoder (${e.javaClass.simpleName}). Recording is Off.")
            return false
        }
        val t = FrameTee(writer::write)
        val minBuf = AudioRecord.getMinBufferSize(SAMPLE_RATE, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT)
        val record = try {
            AudioRecord(MediaRecorder.AudioSource.MIC, SAMPLE_RATE, AudioFormat.CHANNEL_IN_MONO,
                AudioFormat.ENCODING_PCM_16BIT, maxOf(minBuf, FRAME_SAMPLES * 2 * 10))
        } catch (e: SecurityException) {
            writer.seal()
            alert("Can't record: the microphone permission is missing. Recording is Off.")
            return false
        }
        if (record.state != AudioRecord.STATE_INITIALIZED) {
            record.release()
            writer.seal()
            alert("Can't record: the microphone is unavailable. Recording is Off.")
            return false
        }
        // Until plan 5 can see an external mic come and go, capture only from the built-in mic,
        // so a plugged-in device can never be recorded under the wrong identity (FR-018).
        getSystemService(AudioManager::class.java).getDevices(AudioManager.GET_DEVICES_INPUTS)
            .firstOrNull { it.type == AudioDeviceInfo.TYPE_BUILTIN_MIC }
            ?.let { record.setPreferredDevice(it) }
        tee = t
        wakeLock.acquire(WAKE_LEASE_MS)
        captureThread = Thread({
            record.startRecording()
            val frame = ShortArray(FRAME_SAMPLES)
            while (!Thread.currentThread().isInterrupted) {
                val n = record.read(frame, 0, FRAME_SAMPLES)
                if (n > 0) t.push(frame.copyOf(n))
            }
            record.stop()
            record.release()
        }, "voice-capture").also { it.start() }
        return true
    }

    private fun stopCapture() {
        tee?.close()
        tee = null
        captureThread?.interrupt()
        captureThread?.join(1_000)
        captureThread = null
        if (wakeLock.isHeld) wakeLock.release()
    }

    // --- Notifications ----------------------------------------------------------------------------

    private fun ongoing(title: String, text: String): Notification {
        val toggle = PendingIntent.getService(this, 0,
            Intent(this, CaptureService::class.java).setAction(ACTION_TOGGLE), PendingIntent.FLAG_IMMUTABLE)
        val open = PendingIntent.getActivity(this, 0,
            Intent(this, SettingsActivity::class.java), PendingIntent.FLAG_IMMUTABLE)
        return Notification.Builder(this, "mode")
            .setSmallIcon(android.R.drawable.ic_btn_speak_now)
            .setContentTitle(title)
            .setContentText(text)
            .setOngoing(true)
            .setVisibility(Notification.VISIBILITY_PUBLIC) // visible on the lock screen (FR-003)
            .setContentIntent(open)
            .addAction(Notification.Action.Builder(null, "Toggle", toggle).build())
            .build()
    }

    private fun alert(text: String) {
        getSystemService(NotificationManager::class.java).notify(NOTE_ALERT,
            Notification.Builder(this, "alerts")
                .setSmallIcon(android.R.drawable.ic_dialog_alert)
                .setContentTitle("Voice")
                .setContentText(text)
                .setVisibility(Notification.VISIBILITY_PUBLIC)
                .setAutoCancel(true)
                .build())
    }
}
```

- [ ] **Step 2: Build, lint, test**

Run: `JAVA_HOME=$HOME/.local/opt/jdk-17.0.20.1+1 ANDROID_HOME=$HOME/Android/sdk $HOME/.local/opt/gradle-9.7.1/bin/gradle -p features/voice-capture/android --console=plain :app:lintDebug :app:assembleDebug :core:test --rerun`
Expected: `BUILD SUCCESSFUL`; no lint errors, and no warnings beyond plan 3's accepted four; the APK about 2.9 MB; core 52 tests.

- [ ] **Step 3: Commit**

```bash
git add features/voice-capture/android/app/src/main/kotlin/lmf/voice/app/OpusSegmentWriter.kt features/voice-capture/android/app/src/main/kotlin/lmf/voice/app/SegmentSync.kt features/voice-capture/android/app/src/main/kotlin/lmf/voice/app/CaptureService.kt
git commit -m "feat(voice-capture): Opus segments on the phone, synced and deleted only on receipt

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01YK4Hi3cmZm4ZLpE4ddGMTG"
```

---

### Task 3: On the A16, after SC-005 finishes (operator present)

⚠️ **Not before the SC-005 run has been read** (plan 3, Task 5). Installing kills the agent. Record every result in `Hardware/wearable-rig.md`, witnessed or attested.

- [ ] **Step 1: Install.** Plug in USB. Run `~/Android/sdk/platform-tools/adb install -r features/voice-capture/android/app/build/outputs/apk/debug/app-debug.apk`, then **Start agent** in the app.
- [ ] **Step 2: One short segment.** At home: Passive, speak for about a minute, then Off. Expected on the phone: `adb shell run-as lmf.voice.app ls files/segments` is empty within about a minute (synced and deleted). Expected on Gretchen: `~/Documents/vault/voice/audio/YYYY/MM/DD/<id>.opus` and `.json` exist.
- [ ] **Step 3: The base decodes Android's Ogg.** Within a minute or so: `transcripts/YYYY/MM/DD/<id>.md` exists, with what was said; `errors/` is empty. **This is the check for Review Focus 5.** If the base can't decode it, `errors/<id>.json` says why.
- [ ] **Step 4: Nothing dropped.** Compare the transcript's metadata (`end_ms − start_ms`) with the wall time the segment ran. They should agree within a second (FR-021).
- [ ] **Step 5: Rollover and media.** Passive for 6 minutes with music playing for part of it. Expected: two segments; the first's `media_playing` covers the music.
- [ ] **Step 6: A crash mid-segment.** In Passive, `adb shell am kill lmf.voice.app`; Start agent again. Expected: the alert "1 unfinished segment file(s) … kept aside", and `files/segments/orphans/` holds the `.part`.
- [ ] **Step 7: Base unreachable.** Stop the base (`cd ~/git && docker compose stop voice-base`), record two segments, then start it again. Expected: both sync afterwards, and none is lost (SC-002).

---

### Task 4: Docs and spec status

- [ ] **Step 1:** In `features/voice-capture/README.md`, add under **The base**: "The phone writes 5-minute Opus segments to `filesDir/segments/` and deletes each only after `GET /segments/<id>` returns `received: true`. The metadata contract is locked by `specs/004-voice-capture-stage0/contracts/segment-meta.example.json`, which both sides' tests check."
- [ ] **Step 2:** In `specs/004-voice-capture-stage0/spec.md`, set `**Status**` to include "4 (segments and sync)".
- [ ] **Step 3: Commit**

```bash
git add features/voice-capture/README.md specs/004-voice-capture-stage0/spec.md
git commit -m "docs(004): plan 4 (segments and sync) implemented

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01YK4Hi3cmZm4ZLpE4ddGMTG"
```
