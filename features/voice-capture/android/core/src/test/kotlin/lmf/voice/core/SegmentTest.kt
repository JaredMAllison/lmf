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

    @Test fun `a span that opened after the audio ended is clamped, never inverted`() {
        // Review finding: span offsets use the monotonic clock, the end uses the sample count,
        // which lags by the recorder's start latency. An inverted span makes the base refuse the segment.
        val m = MediaSpans()
        m.observe(299_800, true)
        assertEquals(listOf(299_500L to 299_500L), m.finish(299_500))
        val n = MediaSpans()
        n.observe(100, true); n.observe(301_000, false)
        assertEquals(listOf(100L to 300_000L), n.finish(300_000))
    }

    @Test fun `media already playing carries into the next segment`() {
        val m = MediaSpans(playingAtStart = true)
        assertEquals(listOf(0L to 1_000L), m.finish(1_000))
    }

    @Test fun `crash leftovers are found, but never the segment being written`() {
        // Review finding: "Start agent" while recording moved the live .part into orphans/.
        val names = listOf("A.opus.part", "B.opus", "B.json", "C.opus", "D.json.tmp", "E.opus.part", "quarantine")
        assertEquals(listOf("C.opus", "D.json.tmp", "E.opus.part"), Orphans.find(names, openId = "A"))
        assertEquals(listOf("A.opus.part", "C.opus", "D.json.tmp", "E.opus.part"), Orphans.find(names, openId = null))
    }
}
