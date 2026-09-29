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

    private val on = Config(passiveEnabled = true)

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
}
