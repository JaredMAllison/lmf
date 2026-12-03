package lmf.voice.core

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue
import lmf.voice.core.UtteranceSession.Phase

class UtteranceTest {
    private val speech = -20.0
    private val quiet = -90.0

    private fun listening(at: Long = 0): UtteranceSession {
        val s = UtteranceSession()
        assertEquals(listOf(UEffect.OpenInput, UEffect.StartRecognizer), s.on(UEvent.Press(at)))
        return s
    }

    private fun recognizing(): UtteranceSession {
        val s = listening()
        s.on(UEvent.Level(speech, 100))
        assertEquals(listOf(UEffect.CloseInput, UEffect.FinishRecognizer), s.on(UEvent.Press(500)))
        return s
    }

    private fun responding(): UtteranceSession {
        val s = recognizing()
        s.on(UEvent.Heard("status", 600))
        assertEquals(Phase.RESPONDING, s.phase)
        return s
    }

    @Test fun `press from idle starts listening`() {
        val s = UtteranceSession()
        assertEquals(Phase.IDLE, s.phase)
        assertEquals(listOf(UEffect.OpenInput, UEffect.StartRecognizer), s.on(UEvent.Press(0)))
        assertEquals(Phase.LISTENING, s.phase)
    }

    @Test fun `a press while listening ends it`() {
        val s = listening()
        assertEquals(listOf(UEffect.CloseInput, UEffect.FinishRecognizer), s.on(UEvent.Press(400)))
        assertEquals(Phase.RECOGNIZING, s.phase)
    }

    @Test fun `silence after speech ends listening at 1_5 s`() {
        val s = listening()
        s.on(UEvent.Level(speech, 1_000))
        assertTrue(s.on(UEvent.Level(quiet, 2_499)).isEmpty())
        assertEquals(listOf(UEffect.CloseInput, UEffect.FinishRecognizer), s.on(UEvent.Level(quiet, 2_500)))
        assertEquals(Phase.RECOGNIZING, s.phase)
    }

    @Test fun `a tick also ends listening on silence after speech`() {
        val s = listening()
        s.on(UEvent.Level(speech, 1_000))
        assertEquals(listOf(UEffect.CloseInput, UEffect.FinishRecognizer), s.on(UEvent.Tick(2_500)))
    }

    @Test fun `speech resets the silence clock`() {
        val s = listening()
        s.on(UEvent.Level(speech, 0))
        assertTrue(s.on(UEvent.Level(quiet, 1_400)).isEmpty())
        assertTrue(s.on(UEvent.Level(speech, 1_420)).isEmpty())
        assertTrue(s.on(UEvent.Level(quiet, 2_900)).isEmpty())
        assertEquals(listOf(UEffect.CloseInput, UEffect.FinishRecognizer), s.on(UEvent.Level(quiet, 2_920)))
    }

    @Test fun `level exactly at the threshold counts as speech`() {
        val s = listening()
        s.on(UEvent.Level(UtterancePolicy.SPEECH_DBFS, 0))
        assertEquals(listOf(UEffect.CloseInput, UEffect.FinishRecognizer), s.on(UEvent.Tick(1_500)))
    }

    @Test fun `silence before any speech never ends listening early`() {
        val s = listening()
        assertTrue(s.on(UEvent.Level(quiet, 10_000)).isEmpty())
        assertTrue(s.on(UEvent.Tick(29_999)).isEmpty())
        assertEquals(Phase.LISTENING, s.phase)
    }

    @Test fun `ten seconds of silence then speech then silence ends normally`() {
        val s = listening()
        assertTrue(s.on(UEvent.Level(quiet, 10_000)).isEmpty())
        assertTrue(s.on(UEvent.Level(speech, 10_020)).isEmpty())
        assertTrue(s.on(UEvent.Level(quiet, 11_519)).isEmpty())
        assertEquals(listOf(UEffect.CloseInput, UEffect.FinishRecognizer), s.on(UEvent.Level(quiet, 11_520)))
    }

    @Test fun `a thirty second monologue ends at the cap`() {
        val s = listening()
        var t = 0L
        while (t < 30_000L) {
            assertTrue(s.on(UEvent.Level(speech, t)).isEmpty(), "ended early at $t")
            t += 20
        }
        assertEquals(listOf(UEffect.CloseInput, UEffect.FinishRecognizer), s.on(UEvent.Level(speech, 30_000)))
    }

    @Test fun `the cap ends it on a tick even with no speech`() {
        val s = listening(1_000)
        assertEquals(listOf(UEffect.CloseInput, UEffect.FinishRecognizer), s.on(UEvent.Tick(31_000)))
    }

    @Test fun `heard text becomes an act with the parsed verb`() {
        val s = recognizing()
        assertEquals(listOf<UEffect>(UEffect.Act(Verb.Capture("buy milk"))), s.on(UEvent.Heard("capture: buy milk", 700)))
        assertEquals(Phase.RESPONDING, s.phase)
    }

    @Test fun `null or blank heard is unrecognized`() {
        val a = recognizing()
        assertEquals(listOf<UEffect>(UEffect.Unrecognized), a.on(UEvent.Heard(null, 700)))
        assertEquals(Phase.RESPONDING, a.phase)
        val b = recognizing()
        assertEquals(listOf<UEffect>(UEffect.Unrecognized), b.on(UEvent.Heard("   ", 700)))
    }

    @Test fun `a recognizer that never answers times out into unrecognized`() {
        val s = recognizing() // entered RECOGNIZING at 500
        assertTrue(s.on(UEvent.Tick(500 + UtterancePolicy.RECOGNIZE_TIMEOUT_MS - 1)).isEmpty())
        assertEquals(listOf(UEffect.CancelRecognizer, UEffect.Unrecognized), s.on(UEvent.Tick(500 + UtterancePolicy.RECOGNIZE_TIMEOUT_MS)))
        assertEquals(Phase.RESPONDING, s.phase)
    }

    @Test fun `a press while recognizing cancels and starts nothing`() {
        val s = recognizing()
        assertEquals(listOf<UEffect>(UEffect.CancelRecognizer), s.on(UEvent.Press(900)))
        assertEquals(Phase.IDLE, s.phase)
    }

    @Test fun `a press while responding stops speaking and starts nothing`() {
        val s = responding()
        assertEquals(listOf<UEffect>(UEffect.StopSpeaking), s.on(UEvent.Press(700)))
        assertEquals(Phase.IDLE, s.phase)
        assertTrue(s.on(UEvent.Spoken(800)).isEmpty())
        assertEquals(Phase.IDLE, s.phase)
    }

    @Test fun `spoken finishes the response quietly`() {
        val s = responding()
        assertTrue(s.on(UEvent.Spoken(2_000)).isEmpty())
        assertEquals(Phase.IDLE, s.phase)
    }

    @Test fun `a reply that keeps making progress is never stalled`() {
        val s = responding() // entered RESPONDING at 600
        var t = 600L
        while (t < 60_600) {
            t += 15_000
            assertTrue(s.on(UEvent.Progress(t)).isEmpty())
            assertTrue(s.on(UEvent.Tick(t + 14_999)).isEmpty())
        }
        assertEquals(Phase.RESPONDING, s.phase)
    }

    @Test fun `twenty seconds without progress still stalls`() {
        val s = responding()
        s.on(UEvent.Progress(5_000))
        assertTrue(s.on(UEvent.Tick(5_000 + UtterancePolicy.RESPOND_STALL_MS - 1)).isEmpty())
        assertEquals(listOf<UEffect>(UEffect.StopSpeaking), s.on(UEvent.Tick(5_000 + UtterancePolicy.RESPOND_STALL_MS)))
        assertEquals(Phase.IDLE, s.phase)
    }

    @Test fun `progress outside responding is ignored`() {
        val idle = UtteranceSession()
        assertTrue(idle.on(UEvent.Progress(1)).isEmpty())
        assertEquals(Phase.IDLE, idle.phase)
        val l = listening()
        assertTrue(l.on(UEvent.Progress(2)).isEmpty())
        assertEquals(Phase.LISTENING, l.phase)
        val r = recognizing() // entered RECOGNIZING at 500
        assertTrue(r.on(UEvent.Progress(4_000)).isEmpty())
        // Progress did not re-arm the recognize timeout.
        assertEquals(listOf(UEffect.CancelRecognizer, UEffect.Unrecognized), r.on(UEvent.Tick(500 + UtterancePolicy.RECOGNIZE_TIMEOUT_MS)))
    }

    @Test fun `a stalled response is stopped after twenty seconds`() {
        val s = responding() // entered RESPONDING at 600
        assertTrue(s.on(UEvent.Tick(600 + UtterancePolicy.RESPOND_STALL_MS - 1)).isEmpty())
        assertEquals(listOf<UEffect>(UEffect.StopSpeaking), s.on(UEvent.Tick(600 + UtterancePolicy.RESPOND_STALL_MS)))
        assertEquals(Phase.IDLE, s.phase)
    }

    @Test fun `events not listed for a phase are ignored`() {
        val idle = UtteranceSession()
        for (e in listOf(UEvent.Level(speech, 1), UEvent.Heard("status", 2), UEvent.Spoken(3), UEvent.Tick(4))) {
            assertTrue(idle.on(e).isEmpty())
            assertEquals(Phase.IDLE, idle.phase)
        }
        val l = listening()
        assertTrue(l.on(UEvent.Heard("status", 5)).isEmpty())
        assertTrue(l.on(UEvent.Spoken(6)).isEmpty())
        assertEquals(Phase.LISTENING, l.phase)
        val r = recognizing()
        assertTrue(r.on(UEvent.Level(speech, 700)).isEmpty())
        assertTrue(r.on(UEvent.Spoken(701)).isEmpty())
        assertEquals(Phase.RECOGNIZING, r.phase)
        val p = responding()
        assertTrue(p.on(UEvent.Level(speech, 700)).isEmpty())
        assertTrue(p.on(UEvent.Heard("map", 701)).isEmpty())
        assertEquals(Phase.RESPONDING, p.phase)
    }

    @Test fun `a second utterance can follow the first`() {
        val s = responding()
        s.on(UEvent.Spoken(1_000))
        assertEquals(listOf(UEffect.OpenInput, UEffect.StartRecognizer), s.on(UEvent.Press(2_000)))
    }

    // Gate (O1): only the instance switch and storage.

    @Test fun `gate refuses when push-to-talk is not enabled`() {
        assertEquals("Push-to-talk isn't enabled for this instance.", UtteranceGate.refusal(Config(), storageOk = true))
    }

    @Test fun `gate refuses when storage is low`() {
        assertEquals("Can't listen: phone storage is full.", UtteranceGate.refusal(Config(activeEnabled = true), storageOk = false))
    }

    // The next two document O1; the guarantee is the gate's signature, which takes no mic or place.
    @Test fun `gate allows an utterance with no mic consent`() {
        // The press is the consent act (O1): a consent set without the current mic does not block.
        val cfg = Config(activeEnabled = true, consentedMics = setOf(MicType.THROAT))
        assertNull(UtteranceGate.refusal(cfg, storageOk = true))
    }

    @Test fun `gate has no place check, so an open mic away from home is allowed`() {
        assertNull(UtteranceGate.refusal(Config(activeEnabled = true), storageOk = true))
    }

    // Inbox lines.

    @Test fun `inbox-bound verbs map to wire verbs`() {
        assertEquals("capture" to "buy milk", InboxLine.forVerb(Verb.Capture("buy milk"), "seg1"))
        assertEquals("query" to "when", InboxLine.forVerb(Verb.Query("when"), "seg1"))
        assertEquals("unmatched" to "blah", InboxLine.forVerb(Verb.Unmatched("blah"), "seg1"))
    }

    @Test fun `other verbs send nothing to the inbox`() {
        for (v in listOf(Verb.Status, Verb.Time, Verb.Map, Verb.Task, Verb.Elaborate, Verb.SetMode(Mode.OFF))) {
            assertNull(InboxLine.forVerb(v, "seg1"), "$v")
        }
    }
}
