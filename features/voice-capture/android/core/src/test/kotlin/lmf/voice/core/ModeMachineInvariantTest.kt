package lmf.voice.core

import kotlin.random.Random
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue
import kotlin.test.fail

/**
 * The safety properties, checked over every short input sequence and many long random ones,
 * rather than the scenarios someone thought to write down.
 */
class ModeMachineInvariantTest {
    private val conditions = listOf(true, false).flatMap { h -> listOf(true, false).map { Conditions(h, it) } }
    private val consent = setOf(MicType.OPEN, MicType.THROAT)
    private val configs = listOf(
        Config(), Config(true, false), Config(false, true), Config(true, true),
        Config(true, true, consent), Config(true, true, setOf(MicType.THROAT)),
    )

    /** Every enabled-flag and consent-set combination, drawn per step so consent changes mid-sequence. */
    private val allConfigs = listOf(true, false).flatMap { p -> listOf(true, false).flatMap { a ->
        listOf(emptySet(), setOf(MicType.OPEN), setOf(MicType.THROAT), consent).map { Config(p, a, it) } } }

    private fun inputs(at: Long): List<Input> = listOf(
        Input.Toggle(at),
        Input.Select(Mode.OFF, at), Input.Select(Mode.PASSIVE, at), Input.Select(Mode.ACTIVE, at),
        Input.Tick(at), Input.Attached(at), Input.Detached(at),
        Input.Declare(MicType.THROAT, true, at), Input.Declare(MicType.THROAT, false, at),
        Input.Declare(MicType.OPEN, true, at), Input.Declare(MicType.UNKNOWN, true, at),
        Input.Declare(MicType.OPEN, false, at), Input.CaptureFailed(at),
    )

    private fun operatorRaise(prev: ModeState, i: Input) = when (i) {
        is Input.Toggle -> prev.mode == Mode.OFF
        is Input.Select -> i.mode != Mode.OFF
        is Input.Declare -> i.andPassive
        else -> false
    }

    /** Checks one step. [capturing] is the capture state implied by every effect so far. */
    private fun check(prev: ModeState, i: Input, c: Conditions, cfg: Config, capturing: Boolean): Pair<ModeState, Boolean> {
        val t = ModeMachine.step(prev, i, c, cfg)
        val next = t.state
        // 1. Only an operator action raises the mode, or the restore of exactly the choice a guard
        //    suspended, announced (FR-001 as amended by wearable-adr-012 / lmf-adr-031).
        val restored = t.effects.filterIsInstance<Effect.Restored>()
        if (prev.mode == Mode.OFF && next.mode != Mode.OFF && !operatorRaise(prev, i)) {
            if (next.setBy != SetBy.RESTORE || prev.suspended != next.mode || restored.singleOrNull()?.mode != next.mode) {
                fail("$i raised $prev to ${next.mode}")
            }
        }
        // 1a. A declaration without Passive never raises, and any declaration clears a suspension
        //     (FR-036). (A no-op declare, with nothing attached, may coincide with a restore that
        //     conditions allow, as a Tick would.)
        if (i is Input.Declare && prev.mode == Mode.OFF && prev.externalAttached && i.mic != MicType.UNKNOWN) {
            if (!i.andPassive) assertEquals(Mode.OFF, next.mode, "declare raised: $prev")
            assertNull(next.suspended, "declare left a suspension: $next")
        }
        if (restored.isNotEmpty()) assertEquals(prev.suspended, restored.single().mode, "restored something never suspended")
        // 1b. Only a guard Off suspends; an operator Off or a mic change never leaves a suspension.
        if (next.suspended != null) assertEquals(SetBy.GUARD, next.setBy, "suspension without a guard Off: $next")
        if (i is Input.Select && i.mode == Mode.OFF) assertNull(next.suspended)
        if (i is Input.Detached || i is Input.Attached) {
            if (prev.externalAttached != next.externalAttached) assertNull(next.suspended)
        }
        if (prev.mode != Mode.OFF && next.mode != Mode.OFF && next.mode != prev.mode && i !is Input.Select) {
            fail("$i changed ${prev.mode} to ${next.mode}")
        }
        // 2. A running mode is always one the guard permits right now.
        if (next.mode != Mode.OFF) assertNull(Guard.refusal(next.mode, next.mic, c, cfg), "running $next under $c $cfg")
        // 3. The effects leave capture running exactly when the mode says so (SC-003).
        var cap = capturing
        for (e in t.effects) when (e) {
            is Effect.StartCapture -> { assertTrue(!cap, "start while capturing"); cap = true; assertEquals(next.mic, e.mic) }
            Effect.StopCapture -> { assertTrue(cap, "stop while stopped"); cap = false }
            else -> {}
        }
        assertEquals(next.mode != Mode.OFF, cap, "mode ${next.mode} but capturing=$cap after $i")
        // 4. A detach never restarts capture, and revokes only after capture has stopped (FR-018).
        // (A no-op detach, with nothing attached, may coincide with a restore that conditions allow.)
        if (i is Input.Detached && prev.externalAttached) {
            assertTrue(t.effects.none { it is Effect.StartCapture }, "a real detach restarted capture: ${t.effects}")
            val revoke = t.effects.indexOf(Effect.RevokeIdentity)
            val stop = t.effects.indexOf(Effect.StopCapture)
            if (stop >= 0 && revoke >= 0) assertTrue(stop < revoke, "revoke before stop: ${t.effects}")
        }
        // 5. The mic is UNKNOWN exactly when an external input is attached but undeclared.
        if (!next.externalAttached) assertEquals(MicType.OPEN, next.mic)
        return next to cap
    }

    @Test fun `every sequence of three steps`() {
        for (cfg in configs) {
            fun walk(s: ModeState, cap: Boolean, depth: Int) {
                if (depth == 3) return
                for (i in inputs(depth + 1L)) for (c in conditions) {
                    val (n, nc) = check(s, i, c, cfg, cap)
                    walk(n, nc, depth + 1)
                }
            }
            walk(ModeMachine.boot(0), false, 0)
            walk(ModeMachine.boot(0, externalAttached = true), false, 0)
        }
    }

    @Test fun `every sequence of two steps with the config changing between them`() {
        fun walk(s: ModeState, cap: Boolean, depth: Int) {
            if (depth == 2) return
            for (cfg in allConfigs) for (i in inputs(depth + 1L)) for (c in conditions) {
                val (n, nc) = check(s, i, c, cfg, cap)
                walk(n, nc, depth + 1)
            }
        }
        walk(ModeMachine.boot(0), false, 0)
        walk(ModeMachine.boot(0, externalAttached = true), false, 0)
    }

    @Test fun `long random sequences`() {
        val rnd = Random(20260929)
        repeat(20_000) {
            var s = ModeMachine.boot(0, externalAttached = rnd.nextBoolean())
            var cap = false
            for (step in 1..30) {
                // The config is drawn per step: consent and enabled flags change under a running mode.
                val r = check(s, inputs(step.toLong()).random(rnd), conditions.random(rnd), allConfigs.random(rnd), cap)
                s = r.first; cap = r.second
            }
        }
    }
}
