package lmf.voice.core

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** Plan 5 final review: declaration, the undeclared-mic message, and a capture failure's Off. */
class DeclareFixTest {
    private val home = Conditions(atHome = true, storageOk = true)
    private val away = Conditions(atHome = false, storageOk = true)
    private val cfg = Config(passiveEnabled = true, activeEnabled = true, consentedMics = setOf(MicType.OPEN, MicType.THROAT))

    private fun run(s: ModeState, i: Input, c: Conditions = home, config: Config = cfg) = ModeMachine.step(s, i, c, config)

    /** Passive on an undeclared mic at home, then suspended by leaving home. */
    private fun suspendedUndeclared(): ModeState {
        val passive = run(ModeMachine.boot(0, externalAttached = true), Input.Toggle(1)).state
        val left = run(passive, Input.Tick(2), c = away).state
        assertEquals(Mode.PASSIVE, left.suspended)
        return left
    }

    // --- I1: a declaration is a mic change, so it clears any suspension (FR-036) ---

    @Test fun `declaring without passive while suspended stays off and restores nothing`() {
        // Throat is allowed away, so before the fix the suspended Passive came back on the new mic.
        val t = run(suspendedUndeclared(), Input.Declare(MicType.THROAT, andPassive = false, atMs = 3), c = away)
        assertEquals(Mode.OFF, t.state.mode)
        assertNull(t.state.suspended)
        assertTrue(t.effects.none { it is Effect.StartCapture }, "${t.effects}")
        assertTrue(t.effects.none { it is Effect.Restored }, "${t.effects}")
        // ...and nothing comes back later either.
        assertEquals(Mode.OFF, run(t.state, Input.Tick(4), c = home).state.mode)
    }

    @Test fun `declaring with passive while suspended is an operator raise, not a restore`() {
        val t = run(suspendedUndeclared(), Input.Declare(MicType.THROAT, andPassive = true, atMs = 3), c = away)
        assertEquals(Mode.PASSIVE, t.state.mode)
        assertEquals(SetBy.OPERATOR, t.state.setBy)
        assertTrue(t.effects.none { it is Effect.Restored })
    }

    // --- I5: declaring without Passive shows the result ---

    @Test fun `declaring without passive is an operator off naming the mic`() {
        val attached = run(ModeMachine.boot(0), Input.Attached(1)).state
        val s = run(attached, Input.Declare(MicType.THROAT, andPassive = false, atMs = 2)).state
        assertEquals(OffCause.OPERATOR, s.cause)
        assertEquals(SetBy.OPERATOR, s.setBy)
        assertEquals("Voice: Off, throat mic", ModeDisplay.title(s))
    }

    @Test fun `off with an undeclared or no external mic names no mic`() {
        assertEquals("Voice: Off", ModeDisplay.title(ModeMachine.boot(0)))
        assertEquals("Voice: Off", ModeDisplay.title(ModeMachine.boot(0, externalAttached = true)))
    }

    @Test fun `a new mic mid-recording points at the prompt`() {
        assertEquals("Off: a new mic was plugged in. Declare it from the prompt.", OffCause.MIC_ATTACHED.message)
    }

    // --- I3: an undeclared mic is never steered to the open-mic switch ---

    private val throatOnly = cfg.copy(consentedMics = setOf(MicType.THROAT))
    private val undeclaredText = "Off: the mic isn't declared, so it counts as an open mic, which isn't allowed here. Declare it from the prompt."

    @Test fun `passive on an undeclared mic without open consent says declare it`() {
        assertEquals(OffCause.MIC_UNDECLARED, Guard.refusal(Mode.PASSIVE, MicType.UNKNOWN, home, throatOnly))
        assertEquals(undeclaredText, OffCause.MIC_UNDECLARED.message)
        val t = run(ModeMachine.boot(0, externalAttached = true), Input.Toggle(1), config = throatOnly)
        val refused = t.effects.single() as Effect.Refused
        assertEquals(OffCause.MIC_UNDECLARED, refused.cause)
        assertTrue(!refused.message.contains("Settings"), refused.message)
    }

    @Test fun `passive on a declared mic without consent keeps the settings text`() {
        val none = cfg.copy(consentedMics = emptySet())
        assertEquals(OffCause.MIC_NOT_CONSENTED, Guard.refusal(Mode.PASSIVE, MicType.THROAT, home, none))
        assertEquals(OffCause.MIC_NOT_CONSENTED, Guard.refusal(Mode.PASSIVE, MicType.OPEN, home, none))
        assertEquals("Off: Passive isn't allowed on this mic. Allow it in Settings.", OffCause.MIC_NOT_CONSENTED.message)
    }

    @Test fun `withdrawing open consent on an undeclared mic suspends with the undeclared text and hint`() {
        val passive = run(ModeMachine.boot(0, externalAttached = true), Input.Toggle(1)).state
        val t = run(passive, Input.Tick(2), config = throatOnly)
        assertEquals(OffCause.MIC_UNDECLARED, t.state.cause)
        assertEquals(Mode.PASSIVE, t.state.suspended)
        assertEquals(Effect.Announce(OffCause.MIC_UNDECLARED), t.effects.last())
        val detail = ModeDisplay.detail(t.state, atHome = true)
        assertTrue(detail.startsWith(undeclaredText), detail)
        assertTrue(detail.contains("Passive resumes if the open mic is allowed"), detail)
        assertTrue(!detail.contains("base"), detail)
        // Open consent coming back restores it, and the disclosure says what changed.
        val back = run(t.state, Input.Tick(3))
        assertEquals(Mode.PASSIVE, back.state.mode)
        val restored = back.effects.filterIsInstance<Effect.Restored>().single()
        assertTrue(restored.message.startsWith("Open mic allowed: Passive resumed."), restored.message)
        assertTrue(restored.message.contains("the mic consent setting paused it"), restored.message)
    }

    // --- M7: a capture failure leaves the display saying why ---

    @Test fun `a capture failure goes off with its own cause and no announce`() {
        val passive = run(ModeMachine.boot(0), Input.Toggle(1)).state
        val t = run(passive, Input.CaptureFailed(2))
        assertEquals(Mode.OFF, t.state.mode)
        assertEquals(OffCause.CAPTURE_FAILED, t.state.cause)
        assertNull(t.state.suspended)
        // The platform has already alerted the specific reason; an Announce would overwrite it.
        assertEquals(listOf(Effect.StopCapture, Effect.SealSegment), t.effects)
        assertEquals("Off: recording failed. See the alert. (Home)", ModeDisplay.detail(t.state, atHome = true))
    }

    @Test fun `a capture failure while off changes nothing`() {
        val off = ModeMachine.boot(0)
        val t = run(off, Input.CaptureFailed(2))
        assertEquals(off, t.state)
        assertTrue(t.effects.isEmpty())
    }

    @Test fun `the controller reports a capture failure`() {
        val sink = object : EffectSink {
            val effects = mutableListOf<Effect>()
            override fun perform(effect: Effect) { effects += effect }
            override fun stateChanged(state: ModeState, atHome: Boolean) {}
        }
        val c = AgentController({ cfg }, HomeTracker(), sink, 0)
        c.probeResult(answered = true, viaVpn = false, atMs = 1)
        c.toggle(1)
        c.captureFailed(2)
        assertEquals(OffCause.CAPTURE_FAILED, c.state.cause)
    }
}
