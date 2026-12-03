package lmf.voice.core

import kotlin.math.abs
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

class UtteranceRepliesTest {

    // --- frame level, which ends an utterance on silence (UtterancePolicy.SPEECH_DBFS) ---

    @Test fun `a full-scale square wave is about 0 dBFS`() {
        val frame = ShortArray(320) { if (it % 2 == 0) Short.MAX_VALUE else Short.MIN_VALUE }
        assertTrue(abs(Levels.dbfs(frame)) < 0.01, "${Levels.dbfs(frame)}")
    }

    @Test fun `half amplitude is about 6 dB down`() {
        val frame = ShortArray(320) { if (it % 2 == 0) 16384 else -16384 }
        assertTrue(abs(Levels.dbfs(frame) + 6.02) < 0.01, "${Levels.dbfs(frame)}")
    }

    @Test fun `digital silence and an empty frame sit at the floor, below a held button`() {
        assertEquals(Levels.FLOOR_DBFS, Levels.dbfs(ShortArray(320)))
        assertEquals(Levels.FLOOR_DBFS, Levels.dbfs(ShortArray(0)))
        assertTrue(Levels.FLOOR_DBFS < -101.5)
    }

    @Test fun `throat-voice level counts as speech and a held button does not`() {
        val voice = ShortArray(320) { if (it % 2 == 0) 3000 else -3000 } // about -20.8 dBFS
        val hum = ShortArray(320) { if (it % 2 == 0) 1 else -1 }
        assertTrue(Levels.dbfs(voice) >= UtterancePolicy.SPEECH_DBFS)
        assertTrue(Levels.dbfs(hum) < UtterancePolicy.SPEECH_DBFS)
    }

    // --- task: the next_up section of /api/map ---

    private val sections = listOf(MapSection("now", "It's Saturday."), MapSection("next_up", "Next up: call the dentist."))

    @Test fun `task speaks the next_up section`() {
        assertEquals("Next up: call the dentist.", NextUp.words(Fetch.OK, sections))
    }

    @Test fun `task says next up is unknown when the cockpit fails or has no next_up`() {
        val unknown = "Next up is unknown: the cockpit isn't answering."
        assertEquals(unknown, NextUp.words(Fetch.UNREACHABLE, emptyList()))
        assertEquals(unknown, NextUp.words(Fetch.REFUSED, sections))
        assertEquals(unknown, NextUp.words(Fetch.OK, sections.take(1)))
        assertEquals(unknown, NextUp.words(Fetch.OK, listOf(MapSection("next_up", "  "))))
    }

    // --- mode by voice ---

    private val off = ModeMachine.boot(0).copy(cause = OffCause.OPERATOR)
    private val passive = off.copy(mode = Mode.PASSIVE, cause = null)

    @Test fun `mode passive says Passive on when it is running`() {
        assertEquals("Passive on.", ModeReply.say(Mode.PASSIVE, passive, refusal = null))
    }

    @Test fun `mode passive refused says the refusal`() {
        assertEquals("Can't switch to passive: phone storage is full.",
            ModeReply.say(Mode.PASSIVE, off, refusal = "Can't switch to passive: phone storage is full."))
    }

    @Test fun `mode passive that started and then failed says why it is off`() {
        val failed = off.copy(cause = OffCause.CAPTURE_FAILED)
        assertEquals(OffCause.CAPTURE_FAILED.message, ModeReply.say(Mode.PASSIVE, failed, refusal = null))
    }

    @Test fun `mode off says Off`() {
        assertEquals("Off.", ModeReply.say(Mode.OFF, off, refusal = null))
    }
}
