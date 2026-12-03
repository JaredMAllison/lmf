package lmf.voice.core

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** wearable-adr-012 under lmf-adr-031: a guard Off suspends the operator's choice; only the operator cancels it. */
class SuspendRestoreTest {
    private val home = Conditions(atHome = true, storageOk = true)
    private val away = Conditions(atHome = false, storageOk = true)
    private val cfg = Config(passiveEnabled = true, activeEnabled = true, consentedMics = setOf(MicType.OPEN, MicType.THROAT))

    private fun run(s: ModeState, i: Input, c: Conditions = home) = ModeMachine.step(s, i, c, cfg)
    private fun passiveAt(ms: Long) = run(ModeMachine.boot(0), Input.Toggle(ms)).state

    @Test fun `leaving home suspends passive and coming home restores it, announced`() {
        val left = run(passiveAt(1_000), Input.Tick(10_000), c = away).state
        assertEquals(Mode.OFF, left.mode)
        assertEquals(Mode.PASSIVE, left.suspended)
        val back = run(left, Input.Tick(70_000), c = home)
        assertEquals(Mode.PASSIVE, back.state.mode)
        assertNull(back.state.suspended)
        assertEquals(Effect.StartCapture(Mode.PASSIVE, MicType.OPEN), back.effects[0])
        val restored = back.effects[1] as Effect.Restored
        assertEquals(Mode.PASSIVE, restored.mode)
        // lmf-adr-031 rule 7: what came back, chosen when, paused by what.
        assertEquals(
            // Rule 7 means the cause as observed: the phone can't tell leaving home from the base going
            // down (found on the A16, 2026-09-30, when the base was stopped at home).
            "Base answering again: Passive resumed. You turned it on 1 min 9 s ago; the base not answering (counts as away) paused it 1 min 0 s ago.",
            restored.message,
        )
    }

    @Test fun `a manual off is a choice and is never restored`() {
        val off = run(passiveAt(1_000), Input.Toggle(2_000)).state
        assertNull(off.suspended)
        val t = run(run(off, Input.Tick(3_000), c = away).state, Input.Tick(4_000), c = home)
        assertEquals(Mode.OFF, t.state.mode)
        assertTrue(t.effects.isEmpty())
    }

    @Test fun `a manual off while suspended cancels the suspension`() {
        val left = run(passiveAt(1_000), Input.Tick(2_000), c = away).state
        val chosen = run(left, Input.Select(Mode.OFF, 3_000), c = away).state
        assertNull(chosen.suspended)
        assertEquals(Mode.OFF, run(chosen, Input.Tick(4_000), c = home).state.mode)
    }

    @Test fun `no restore while the guard still refuses`() {
        val left = run(passiveAt(1_000), Input.Tick(2_000), c = away).state
        val still = run(left, Input.Tick(3_000), c = away)
        assertEquals(Mode.OFF, still.state.mode)
        assertEquals(Mode.PASSIVE, still.state.suspended)
        assertTrue(still.effects.isEmpty())
    }

    @Test fun `unplugging the mic changes the choice's meaning, so nothing is restored`() {
        // lmf-adr-031 rule 5.
        val attached = run(ModeMachine.boot(0), Input.Attached(1)).state
        val throat = run(attached, Input.Declare(MicType.THROAT, true, 2), c = away).state
        val detached = run(throat, Input.Detached(3), c = away).state
        assertNull(detached.suspended)
        assertEquals(Mode.OFF, run(detached, Input.Tick(4), c = home).state.mode)
    }

    @Test fun `an attach while suspended clears it too`() {
        val left = run(passiveAt(1_000), Input.Tick(2_000), c = away).state
        val att = run(left, Input.Attached(3_000), c = away).state
        assertNull(att.suspended)
    }

    @Test fun `a restart never restores`() {
        // lmf-adr-031 rule 6, FR-012.
        assertNull(ModeMachine.boot(0).suspended)
    }

    @Test fun `storage freed restores a passive that a full disk suspended`() {
        val full = run(passiveAt(1_000), Input.Tick(2_000), c = home.copy(storageOk = false)).state
        assertEquals(OffCause.STORAGE_FULL, full.cause)
        assertEquals(Mode.PASSIVE, full.suspended)
        val freed = run(full, Input.Tick(3_000), c = home)
        assertEquals(Mode.PASSIVE, freed.state.mode)
        assertTrue((freed.effects[1] as Effect.Restored).message.startsWith("Storage available again: Passive resumed."))
    }

    @Test fun `the display says a suspended choice will come back`() {
        val left = run(passiveAt(1_000), Input.Tick(2_000), c = away).state
        assertTrue(ModeDisplay.detail(left, atHome = false).contains("Passive resumes when the base answers"))
    }

    @Test fun `withdrawing consent stops a running passive and suspends it`() {
        val t = ModeMachine.step(passiveAt(1_000), Input.Tick(2_000), home, cfg.copy(consentedMics = emptySet()))
        assertEquals(Mode.OFF, t.state.mode)
        assertEquals(OffCause.MIC_NOT_CONSENTED, t.state.cause)
        assertEquals(Mode.PASSIVE, t.state.suspended)
        assertEquals(listOf(Effect.StopCapture, Effect.SealSegment, Effect.Announce(OffCause.MIC_NOT_CONSENTED)), t.effects)
    }

    @Test fun `consent coming back restores the suspended passive, announced`() {
        val withdrawn = ModeMachine.step(passiveAt(1_000), Input.Tick(2_000), home, cfg.copy(consentedMics = emptySet())).state
        val back = run(withdrawn, Input.Tick(3_000))
        assertEquals(Mode.PASSIVE, back.state.mode)
        assertEquals(Effect.StartCapture(Mode.PASSIVE, MicType.OPEN), back.effects[0])
        val restored = back.effects[1] as Effect.Restored
        assertEquals(OffCause.MIC_NOT_CONSENTED, restored.pausedBy)
        assertTrue(restored.message.startsWith("Consent given: Passive resumed."))
        assertTrue(restored.message.contains("the mic consent setting paused it"))
    }

    @Test fun `the display says consent, not the base, will bring a suspended choice back`() {
        val withdrawn = ModeMachine.step(passiveAt(1_000), Input.Tick(2_000), home, cfg.copy(consentedMics = emptySet())).state
        val detail = ModeDisplay.detail(withdrawn, atHome = true)
        assertTrue(detail.contains("Passive resumes when the mic is allowed"))
        assertTrue(!detail.contains("base"))
    }
}
