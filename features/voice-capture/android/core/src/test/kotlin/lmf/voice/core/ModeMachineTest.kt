package lmf.voice.core

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull

class ModeMachineTest {
    private val home = Conditions(atHome = true, storageOk = true)
    private val away = Conditions(atHome = false, storageOk = true)
    private val cfg = Config(passiveEnabled = true, activeEnabled = true, consentedMics = setOf(MicType.OPEN, MicType.THROAT))

    private fun run(s: ModeState, i: Input, c: Conditions = home, config: Config = cfg) = ModeMachine.step(s, i, c, config)

    @Test fun `boots off`() {
        // FR-012, edge case "the phone reboots".
        val s = ModeMachine.boot(0)
        assertEquals(Mode.OFF, s.mode)
        assertEquals(OffCause.BOOT, s.cause)
    }

    @Test fun `toggle raises to passive and lowers to off`() {
        // US2 scenarios 1 and 2.
        val up = run(ModeMachine.boot(0), Input.Toggle(1))
        assertEquals(Mode.PASSIVE, up.state.mode)
        assertEquals(listOf<Effect>(Effect.StartCapture(Mode.PASSIVE, MicType.OPEN)), up.effects)
        val down = run(up.state, Input.Toggle(2))
        assertEquals(Mode.OFF, down.state.mode)
        assertEquals(listOf(Effect.StopCapture, Effect.SealSegment), down.effects)
    }

    @Test fun `a refused raise stays off and says why`() {
        // US2 scenario 2, second half.
        val t = run(ModeMachine.boot(0), Input.Toggle(1), c = away)
        assertEquals(Mode.OFF, t.state.mode)
        assertEquals(listOf<Effect>(Effect.Refused(Mode.PASSIVE, OffCause.AWAY_FROM_HOME)), t.effects)
    }

    @Test fun `leaving home forces off with a reason`() {
        // US3 scenario 1.
        val passive = run(ModeMachine.boot(0), Input.Toggle(1)).state
        val t = run(passive, Input.Tick(2), c = away)
        assertEquals(Mode.OFF, t.state.mode)
        assertEquals(SetBy.GUARD, t.state.setBy)
        assertEquals(listOf(Effect.StopCapture, Effect.SealSegment, Effect.Announce(OffCause.AWAY_FROM_HOME)), t.effects)
    }

    @Test fun `a guard off is restored when home returns`() {
        // FR-020 as amended by wearable-adr-012 (lmf-adr-031): the guard suspended the choice, so it comes back.
        val passive = run(ModeMachine.boot(0), Input.Toggle(1)).state
        val forced = run(passive, Input.Tick(2), c = away).state
        val t = run(forced, Input.Tick(3), c = home)
        assertEquals(Mode.PASSIVE, t.state.mode)
        assertEquals(SetBy.RESTORE, t.state.setBy)
        assertEquals(true, t.effects.any { it is Effect.Restored })
    }

    @Test fun `active cannot be selected as a standing mode, even when enabled`() {
        // FR-001 amended: Active is the label of a push-to-talk utterance, never a mode to sit in.
        val passive = run(ModeMachine.boot(0), Input.Toggle(1)).state
        val t = run(passive, Input.Select(Mode.ACTIVE, 2))
        assertEquals(passive, t.state)
        assertEquals(listOf<Effect>(Effect.Refused(Mode.ACTIVE, OffCause.NOT_A_MODE)), t.effects)
    }

    @Test fun `active cannot be selected from off either`() {
        val off = ModeMachine.boot(0)
        val t = run(off, Input.Select(Mode.ACTIVE, 1))
        assertEquals(off, t.state)
        assertEquals(listOf<Effect>(Effect.Refused(Mode.ACTIVE, OffCause.NOT_A_MODE)), t.effects)
    }

    @Test fun `attaching prompts a declaration and marks the mic unknown`() {
        val t = run(ModeMachine.boot(0), Input.Attached(1))
        assertEquals(MicType.UNKNOWN, t.state.mic)
        assertEquals(listOf<Effect>(Effect.PromptDeclare), t.effects)
    }

    @Test fun `declare and passive in one action`() {
        // US4 scenario 4, FR-019.
        val attached = run(ModeMachine.boot(0), Input.Attached(1)).state
        val t = run(attached, Input.Declare(MicType.THROAT, andPassive = true, atMs = 2), c = away)
        assertEquals(Mode.PASSIVE, t.state.mode)
        assertEquals(MicType.THROAT, t.state.mic)
        assertEquals(listOf<Effect>(Effect.StartCapture(Mode.PASSIVE, MicType.THROAT)), t.effects)
    }

    @Test fun `declining keeps off with the mic declared`() {
        // FR-019, second sentence.
        val attached = run(ModeMachine.boot(0), Input.Attached(1)).state
        val t = run(attached, Input.Declare(MicType.THROAT, andPassive = false, atMs = 2))
        assertEquals(Mode.OFF, t.state.mode)
        assertEquals(MicType.THROAT, t.state.mic)
    }

    @Test fun `detach stops, seals, revokes, goes off and announces, in that order`() {
        // US4 scenario 2, FR-018.
        val attached = run(ModeMachine.boot(0), Input.Attached(1)).state
        val throat = run(attached, Input.Declare(MicType.THROAT, andPassive = true, atMs = 2), c = away).state
        val t = run(throat, Input.Detached(3), c = away)
        assertEquals(
            listOf(Effect.StopCapture, Effect.SealSegment, Effect.RevokeIdentity, Effect.Announce(OffCause.MIC_DETACHED)),
            t.effects,
        )
        assertEquals(Mode.OFF, t.state.mode)
        assertEquals(MicType.OPEN, t.state.mic)
    }

    @Test fun `detach at home does not fall back to the built-in mic`() {
        // US4 scenario 3: the guard would allow Passive here, but detach still means Off.
        val attached = run(ModeMachine.boot(0), Input.Attached(1)).state
        val throat = run(attached, Input.Declare(MicType.THROAT, andPassive = true, atMs = 2)).state
        val t = run(throat, Input.Detached(3), c = home)
        assertEquals(Mode.OFF, t.state.mode)
        assertEquals(false, t.effects.any { it is Effect.StartCapture })
    }

    @Test fun `attaching mid-recording seals and stops before the source changes`() {
        val passive = run(ModeMachine.boot(0), Input.Toggle(1)).state
        val t = run(passive, Input.Attached(2))
        assertEquals(Mode.OFF, t.state.mode)
        assertEquals(
            listOf(Effect.StopCapture, Effect.SealSegment, Effect.Announce(OffCause.MIC_ATTACHED), Effect.PromptDeclare),
            t.effects,
        )
    }

    @Test fun `the built-in mic cannot be declared`() {
        // FR-017: only an attached external input has an identity to declare.
        val t = run(ModeMachine.boot(0), Input.Declare(MicType.THROAT, andPassive = true, atMs = 1))
        assertEquals(MicType.OPEN, t.state.mic)
        assertEquals(Mode.OFF, t.state.mode)
    }

    @Test fun `redeclaring while recording is ignored`() {
        val attached = run(ModeMachine.boot(0), Input.Attached(1)).state
        val throat = run(attached, Input.Declare(MicType.THROAT, andPassive = true, atMs = 2)).state
        val t = run(throat, Input.Declare(MicType.OPEN, andPassive = false, atMs = 3))
        assertEquals(throat, t.state)
        assertEquals(emptyList(), t.effects)
    }

    @Test fun `a flapping jack never leaves capture running`() {
        // Review focus: a worn 3.5 mm contact bounces attach/detach many times in a second.
        var s = run(run(ModeMachine.boot(0), Input.Attached(1)).state, Input.Declare(MicType.THROAT, true, 2), c = away).state
        var starts = 0
        for (i in 0 until 20) {
            val t = run(s, if (i % 2 == 0) Input.Detached(10L + i) else Input.Attached(10L + i), c = away)
            starts += t.effects.count { it is Effect.StartCapture }
            s = t.state
        }
        assertEquals(0, starts)
        assertEquals(Mode.OFF, s.mode)
        assertEquals(MicType.UNKNOWN, s.mic) // last event was an attach: undeclared again
    }

    @Test fun `toggling on with full storage is refused and explained`() {
        // Review focus: storage fills while Off; the next toggle must say why nothing started.
        val t = run(ModeMachine.boot(0), Input.Toggle(1), c = home.copy(storageOk = false))
        assertEquals(Mode.OFF, t.state.mode)
        assertEquals(listOf<Effect>(Effect.Refused(Mode.PASSIVE, OffCause.STORAGE_FULL)), t.effects)
    }

    @Test fun `refusing a switch while recording does not claim to be off`() {
        // Review finding: Passive running, Active refused. Recording carries on, so the
        // operator must not be told "Off".
        val passive = run(ModeMachine.boot(0), Input.Toggle(1)).state
        val t = run(passive, Input.Select(Mode.ACTIVE, 2))
        assertEquals(Mode.PASSIVE, t.state.mode)
        assertEquals(listOf<Effect>(Effect.Refused(Mode.ACTIVE, OffCause.NOT_A_MODE)), t.effects)
        assertEquals("Can't switch to active: Active isn't a mode. Press the button to speak a command.", (t.effects[0] as Effect.Refused).message)
    }

    @Test fun `a refused active does not suspend or restore anything`() {
        val passive = run(ModeMachine.boot(0), Input.Toggle(1)).state
        assertNull(run(passive, Input.Select(Mode.ACTIVE, 2)).state.suspended)
    }

    @Test fun `a mic already plugged in at boot is known, so unplugging it still stops capture`() {
        // Review finding: FR-018 must hold for a device that was attached before the app started.
        val booted = ModeMachine.boot(0, externalAttached = true)
        assertEquals(MicType.UNKNOWN, booted.mic)
        val passive = run(booted, Input.Toggle(1), c = home).state
        val t = run(passive, Input.Detached(2), c = home)
        assertEquals(
            listOf(Effect.StopCapture, Effect.SealSegment, Effect.RevokeIdentity, Effect.Announce(OffCause.MIC_DETACHED)),
            t.effects,
        )
        assertEquals(Mode.OFF, t.state.mode)
    }
}
