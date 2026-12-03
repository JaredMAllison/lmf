package lmf.voice.core

import kotlin.test.Test
import kotlin.test.assertEquals

class AgentControllerTest {
    private class Recorder : EffectSink {
        val effects = mutableListOf<Effect>()
        val shown = mutableListOf<Pair<Mode, Boolean>>()
        override fun perform(effect: Effect) { effects += effect }
        override fun stateChanged(state: ModeState, atHome: Boolean) { shown += state.mode to atHome }
    }

    private val on = Config(passiveEnabled = true, consentedMics = setOf(MicType.OPEN, MicType.THROAT))

    @Test fun `a new agent is off and nothing runs`() {
        // FR-012: the service starting is a restart; it never resumes a mode.
        val c = AgentController({ on }, HomeTracker(), Recorder(), 0)
        assertEquals(Mode.OFF, c.state.mode)
    }

    @Test fun `home comes only from a non-VPN answer`() {
        // wearable-adr-010, end to end through the controller.
        val r = Recorder()
        val c = AgentController({ on }, HomeTracker(), r, 0)
        c.probeResult(answered = true, viaVpn = true, atMs = 1_000)
        c.toggle(1_000)
        assertEquals(Mode.OFF, c.state.mode)
        assertEquals(listOf<Effect>(Effect.Refused(Mode.PASSIVE, OffCause.AWAY_FROM_HOME)), r.effects)
        c.probeResult(answered = true, viaVpn = false, atMs = 2_000)
        c.toggle(2_000)
        assertEquals(Mode.PASSIVE, c.state.mode)
    }

    @Test fun `losing the base forces off within the budget`() {
        // SC-004: probe every 10 s, tick every 5 s, stale after 45 s.
        val r = Recorder()
        val c = AgentController({ on }, HomeTracker(), r, 0)
        c.probeResult(true, false, 0)
        c.toggle(0)
        var t = 0L
        while (c.state.mode != Mode.OFF && t < 120_000) { t += 5_000; c.tick(t, storageOk = true) }
        assertEquals(Mode.OFF, c.state.mode)
        assertEquals(true, t <= 60_000, "forced off at $t ms")
    }

    @Test fun `every step reports the state for display`() {
        val r = Recorder()
        val c = AgentController({ on }, HomeTracker(), r, 0)
        c.probeResult(true, false, 0)
        c.toggle(0)
        c.toggle(1)
        assertEquals(listOf(Mode.PASSIVE to true, Mode.OFF to true), r.shown)
    }

    @Test fun `config is read at each step, so disabling passive takes effect on the next tick`() {
        var cfg = on
        val c = AgentController({ cfg }, HomeTracker(), Recorder(), 0)
        c.probeResult(true, false, 0)
        c.toggle(0)
        cfg = Config()
        c.tick(1, storageOk = true)
        assertEquals(Mode.OFF, c.state.mode)
        assertEquals(OffCause.DISABLED, c.state.cause)
    }

    @Test fun `boot with an external input already attached has an undeclared mic`() {
        val c = AgentController({ on }, HomeTracker(), Recorder(), 0, externalAttachedAtBoot = true)
        assertEquals(MicType.UNKNOWN, c.state.mic)
        assertEquals(true, c.state.externalAttached)
    }

    @Test fun `detaching during passive stops, seals, revokes, announces and falls back to the open mic`() {
        val r = Recorder()
        val c = AgentController({ on }, HomeTracker(), r, 0)
        c.probeResult(true, false, 0)
        c.attached(1)
        c.declare(MicType.THROAT, andPassive = true, nowMs = 2)
        r.effects.clear()
        c.detached(3)
        assertEquals(
            listOf(Effect.StopCapture, Effect.SealSegment, Effect.RevokeIdentity, Effect.Announce(OffCause.MIC_DETACHED)),
            r.effects,
        )
        assertEquals(Mode.OFF, c.state.mode)
        assertEquals(MicType.OPEN, c.state.mic)
    }

    @Test fun `attaching while off prompts for a declaration`() {
        val r = Recorder()
        val c = AgentController({ on }, HomeTracker(), r, 0)
        c.attached(1)
        assertEquals(listOf<Effect>(Effect.PromptDeclare), r.effects)
    }

    @Test fun `declaring a consented mic with passive starts it in one action`() {
        val r = Recorder()
        val c = AgentController({ on }, HomeTracker(), r, 0)
        c.attached(1)
        r.effects.clear()
        c.declare(MicType.THROAT, andPassive = true, nowMs = 2)
        assertEquals(Mode.PASSIVE, c.state.mode)
        assertEquals(listOf<Effect>(Effect.StartCapture(Mode.PASSIVE, MicType.THROAT)), r.effects)
    }

    @Test fun `declaring without passive leaves the mode off with the mic set`() {
        val c = AgentController({ on }, HomeTracker(), Recorder(), 0)
        c.attached(1)
        c.declare(MicType.THROAT, andPassive = false, nowMs = 2)
        assertEquals(Mode.OFF, c.state.mode)
        assertEquals(MicType.THROAT, c.state.mic)
    }

    @Test fun `declaring a mic that is not consented sets the mic and refuses passive by name`() {
        val r = Recorder()
        val c = AgentController({ on.copy(consentedMics = setOf(MicType.OPEN)) }, HomeTracker(), r, 0)
        c.attached(1)
        r.effects.clear()
        c.declare(MicType.THROAT, andPassive = true, nowMs = 2)
        assertEquals(MicType.THROAT, c.state.mic)
        assertEquals(Mode.OFF, c.state.mode)
        assertEquals(listOf<Effect>(Effect.Refused(Mode.PASSIVE, OffCause.MIC_NOT_CONSENTED)), r.effects)
    }
}
