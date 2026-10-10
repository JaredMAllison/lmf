package lmf.voice.core

/** Something that happened. Every input carries the time it happened. */
sealed interface Input {
    val atMs: Long

    /** The one-action toggle between Off and Passive (FR-002). */
    data class Toggle(override val atMs: Long) : Input

    /** The operator picks a mode directly. */
    data class Select(val mode: Mode, override val atMs: Long) : Input

    /** Periodic re-check of the guard against current conditions. */
    data class Tick(override val atMs: Long) : Input

    /** An external audio input appeared. */
    data class Attached(override val atMs: Long) : Input

    /** The external audio input went away. */
    data class Detached(override val atMs: Long) : Input

    /** The operator says what the attached input is, optionally starting Passive in the same action (FR-019). */
    data class Declare(val mic: MicType, val andPassive: Boolean, override val atMs: Long) : Input

    /** The platform could not open or keep the mic. It has already alerted the specific reason. */
    data class CaptureFailed(override val atMs: Long) : Input
}

/** What the platform layer must do, in list order. Order is part of the contract (FR-018). */
sealed interface Effect {
    data object StopCapture : Effect
    data object SealSegment : Effect
    data object RevokeIdentity : Effect
    data class StartCapture(val mode: Mode, val mic: MicType) : Effect
    /** The mode is now Off, and why. */
    data class Announce(val cause: OffCause) : Effect

    /**
     * A raise or switch to [mode] was refused and nothing changed. Distinct from [Announce]:
     * whatever was running is still running, so the operator must not be told "Off".
     */
    /**
     * A suspended operator choice came back (lmf-adr-031 rules 3 and 7): what came back, how long
     * ago it was chosen, and what had paused it. Durations, not clock times, because the core
     * only sees monotonic time.
     */
    data class Restored(val mode: Mode, val pausedBy: OffCause, val sinceChoiceMs: Long?, val sincePausedMs: Long) : Effect {
        val message: String get() {
            val name = mode.name.lowercase().replaceFirstChar { it.uppercase() }
            val (lead, what) = when (pausedBy) {
                OffCause.STORAGE_FULL -> "Storage available again" to "a full disk"
                OffCause.DISABLED -> "Re-enabled" to "the setting"
                OffCause.MIC_NOT_CONSENTED -> "Consent given" to "the mic consent setting"
                OffCause.MIC_UNDECLARED -> "Open mic allowed" to "the mic consent setting"
                // Say what the phone observed, not a guess at why: it can't tell leaving home from the base going down.
                else -> "Base answering again" to "the base not answering (counts as away)"
            }
            val chose = sinceChoiceMs?.let { "You turned it on ${ago(it)} ago" } ?: "You turned it on earlier"
            return "$lead: $name resumed. $chose; $what paused it ${ago(sincePausedMs)} ago."
        }

        private fun ago(ms: Long): String {
            val s = ms / 1000
            return if (s >= 3600) "${s / 3600} h ${(s % 3600) / 60} min" else "${s / 60} min ${s % 60} s"
        }
    }

    data class Refused(val mode: Mode, val cause: OffCause) : Effect {
        val message: String get() = "Can't switch to ${mode.name.lowercase()}: " + cause.message.removePrefix("Off: ")
    }
    data object PromptDeclare : Effect
}

data class Transition(val state: ModeState, val effects: List<Effect>)

/**
 * The mode state machine: pure, no clocks, no Android. The platform feeds it inputs with the
 * current [Conditions] and performs the returned effects in order.
 */
object ModeMachine {
    private val NONE = emptyList<Effect>()

    /**
     * After any restart the mode is Off until the operator sets it (FR-012). The platform must
     * say whether an external input is already attached: one plugged in before start is
     * undeclared, and its later removal must still trigger FR-018.
     */
    fun boot(atMs: Long, externalAttached: Boolean = false) = ModeState(
        mode = Mode.OFF,
        setBy = SetBy.BOOT,
        cause = OffCause.BOOT,
        mic = if (externalAttached) MicType.UNKNOWN else MicType.OPEN,
        externalAttached = externalAttached,
        atMs = atMs,
    )

    /**
     * Apply [input], then re-check the guard. Every step ends with that check, so no input can
     * leave a mode running that current conditions forbid; [Input.Tick] is the step with no
     * input, for when nothing else happens.
     */
    fun step(s: ModeState, input: Input, c: Conditions, cfg: Config): Transition {
        val t = when (input) {
            is Input.Toggle -> select(s, if (s.mode == Mode.OFF) Mode.PASSIVE else Mode.OFF, c, cfg, input.atMs)
            is Input.Select -> select(s, input.mode, c, cfg, input.atMs)
            is Input.Tick -> Transition(s, NONE)
            is Input.Attached -> attached(s, input.atMs)
            is Input.Detached -> detached(s, input.atMs)
            is Input.Declare -> declare(s, input, c, cfg)
            is Input.CaptureFailed -> captureFailed(s, input.atMs)
        }
        return restoreSuspended(enforceGuard(t, c, cfg, input.atMs), c, cfg, input.atMs)
    }

    /** The guard Offs that suspend a choice rather than cancel it (wearable-adr-012). */
    private val SUSPENDING = setOf(OffCause.AWAY_FROM_HOME, OffCause.UNKNOWN_MIC, OffCause.STORAGE_FULL, OffCause.DISABLED, OffCause.MIC_NOT_CONSENTED, OffCause.MIC_UNDECLARED)

    /**
     * lmf-adr-031: when the constraint that suspended the operator's choice lifts, the choice comes
     * back, re-checked against the guard and announced. Never anything the operator didn't choose.
     */
    private fun restoreSuspended(t: Transition, c: Conditions, cfg: Config, atMs: Long): Transition {
        val s = t.state
        val choice = s.suspended ?: return t
        if (s.mode != Mode.OFF || Guard.refusal(choice, s.mic, c, cfg) != null) return t
        val pausedBy = s.cause ?: return t
        val restored = s.copy(mode = choice, setBy = SetBy.RESTORE, cause = null, suspended = null, atMs = atMs)
        val said = Effect.Restored(choice, pausedBy, s.choiceAtMs?.let { atMs - it }, atMs - s.atMs)
        return Transition(restored, t.effects + listOf(Effect.StartCapture(choice, s.mic), said))
    }

    private fun select(s: ModeState, target: Mode, c: Conditions, cfg: Config, atMs: Long): Transition {
        // Active is spoken, one press at a time; there is no standing Active to sit in.
        if (target == Mode.ACTIVE) return Transition(s, listOf(Effect.Refused(target, OffCause.NOT_A_MODE)))
        if (target == s.mode) {
            // Choosing Off while a safety Off is showing is still a choice: it cancels the suspension.
            if (target == Mode.OFF && s.suspended != null) {
                return Transition(s.copy(setBy = SetBy.OPERATOR, cause = OffCause.OPERATOR, suspended = null, atMs = atMs), NONE)
            }
            return Transition(s, NONE)
        }
        if (target == Mode.OFF) {
            // An operator Off is a choice: it cancels any suspension and is itself never restored.
            val off = s.copy(mode = Mode.OFF, setBy = SetBy.OPERATOR, cause = OffCause.OPERATOR, suspended = null, atMs = atMs)
            return Transition(off, listOf(Effect.StopCapture, Effect.SealSegment))
        }
        Guard.refusal(target, s.mic, c, cfg)?.let { return Transition(s, listOf(Effect.Refused(target, it))) }
        val running = s.copy(mode = target, setBy = SetBy.OPERATOR, cause = null, suspended = null, choiceAtMs = atMs, atMs = atMs)
        val start = Effect.StartCapture(target, s.mic)
        val effects = if (s.mode == Mode.OFF) listOf(start) else listOf(Effect.StopCapture, Effect.SealSegment, start)
        return Transition(running, effects)
    }

    /** The guard only lowers. Off is sticky: restored conditions never resume anything (FR-020). */
    private fun enforceGuard(t: Transition, c: Conditions, cfg: Config, atMs: Long): Transition {
        val s = t.state
        if (s.mode == Mode.OFF) return t
        val cause = Guard.refusal(s.mode, s.mic, c, cfg) ?: return t
        // A safety Off suspends the operator's choice; it doesn't cancel it (lmf-adr-031).
        val off = s.copy(mode = Mode.OFF, setBy = SetBy.GUARD, cause = cause,
            suspended = if (cause in SUSPENDING) s.mode else null, atMs = atMs)
        return Transition(off, t.effects + listOf(Effect.StopCapture, Effect.SealSegment, Effect.Announce(cause)))
    }

    /**
     * FR-018, in order: stop capture, seal the segment, revoke the identity, go Off, announce.
     * Holds even at home, where the guard would allow Passive on the built-in mic.
     */
    private fun detached(s: ModeState, atMs: Long): Transition {
        if (!s.externalAttached) return Transition(s, NONE)
        val recording = s.mode != Mode.OFF
        val effects = buildList {
            if (recording) { add(Effect.StopCapture); add(Effect.SealSegment) }
            add(Effect.RevokeIdentity)
            if (recording) add(Effect.Announce(OffCause.MIC_DETACHED))
        }
        val next = s.copy(
            mode = Mode.OFF,
            setBy = if (recording) SetBy.GUARD else s.setBy,
            cause = if (recording) OffCause.MIC_DETACHED else s.cause,
            mic = MicType.OPEN,
            externalAttached = false,
            suspended = null, // the declared mic is gone: not the same choice (lmf-adr-031 rule 5)
            atMs = atMs,
        )
        return Transition(next, effects)
    }

    /**
     * A new input mid-recording would change the source under a segment already labelled with
     * the old mic, so it gets the same treatment as a detach, then a prompt to declare.
     */
    private fun attached(s: ModeState, atMs: Long): Transition {
        if (s.externalAttached) return Transition(s, NONE)
        val recording = s.mode != Mode.OFF
        val effects = buildList {
            if (recording) {
                add(Effect.StopCapture); add(Effect.SealSegment); add(Effect.Announce(OffCause.MIC_ATTACHED))
            }
            add(Effect.PromptDeclare)
        }
        val next = s.copy(
            mode = Mode.OFF,
            setBy = if (recording) SetBy.GUARD else s.setBy,
            cause = if (recording) OffCause.MIC_ATTACHED else s.cause,
            mic = MicType.UNKNOWN,
            externalAttached = true,
            suspended = null, // a different input: not the same choice (lmf-adr-031 rule 5)
            atMs = atMs,
        )
        return Transition(next, effects)
    }

    /**
     * The mic stopped delivering. Off with its own cause, so the display says why. No announce:
     * the platform already alerted the specific reason, and an announce would replace it.
     */
    private fun captureFailed(s: ModeState, atMs: Long): Transition {
        if (s.mode == Mode.OFF) return Transition(s, NONE)
        val off = s.copy(mode = Mode.OFF, setBy = SetBy.GUARD, cause = OffCause.CAPTURE_FAILED, suspended = null, atMs = atMs)
        return Transition(off, listOf(Effect.StopCapture, Effect.SealSegment))
    }

    /**
     * Identity is declared, never inferred (FR-017). Only an attached external input can be
     * declared, only while Off, and only as a known type. A declaration is the operator's act
     * and a mic change, so it clears any suspension (FR-036, lmf-adr-031 rule 5): without
     * Passive it never raises the mode.
     */
    private fun declare(s: ModeState, d: Input.Declare, c: Conditions, cfg: Config): Transition {
        if (!s.externalAttached || s.mode != Mode.OFF || d.mic == MicType.UNKNOWN) return Transition(s, NONE)
        val declared = s.copy(mic = d.mic, setBy = SetBy.OPERATOR, cause = OffCause.OPERATOR, suspended = null, atMs = d.atMs)
        return if (d.andPassive) select(declared, Mode.PASSIVE, c, cfg, d.atMs) else Transition(declared, NONE)
    }
}
