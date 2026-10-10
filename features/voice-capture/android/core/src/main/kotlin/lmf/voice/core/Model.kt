package lmf.voice.core

/**
 * Recording mode. Only the operator raises it; the guard and a detach only lower it (FR-001).
 * ACTIVE is the segment label for a push-to-talk utterance; it can no longer be selected as a standing mode.
 */
enum class Mode { OFF, PASSIVE, ACTIVE }

/** What the live input is. The guard treats UNKNOWN as OPEN (FR-011). */
enum class MicType { OPEN, THROAT, UNKNOWN }

/** Who put the mode where it is. */
/** RESTORE: a suspended operator choice came back when its constraint lifted (lmf-adr-031). */
enum class SetBy { OPERATOR, GUARD, BOOT, RESTORE }

/** Why the mode is Off, or why a raise was refused. [message] is what the operator is told. */
enum class OffCause(val message: String) {
    OPERATOR("Off."),
    BOOT("Off after restart. Set a mode to start recording."),
    AWAY_FROM_HOME("Off: the base isn't answering, so the open mic isn't allowed."),
    UNKNOWN_MIC("Off: the mic isn't declared, so it counts as an open mic, and the base isn't answering."),
    MIC_DETACHED("Off: the mic was unplugged."),
    MIC_ATTACHED("Off: a new mic was plugged in. Declare it from the prompt."),
    STORAGE_FULL("Off: phone storage is full."),
    DISABLED("Off: that mode is not enabled for this instance."),
    MIC_NOT_CONSENTED("Off: Passive isn't allowed on this mic. Allow it in Settings."),
    /** FR-011 + FR-037: an undeclared mic counts as open and the open mic has no consent. Not a settings problem. */
    MIC_UNDECLARED("Off: the mic isn't declared, so it counts as an open mic, which isn't allowed here. Declare it from the prompt."),
    /** The platform could not open or keep the mic; the alert carries the specific reason. */
    CAPTURE_FAILED("Off: recording failed. See the alert."),
    /** FR-001 amended: Active is the label of a push-to-talk utterance, never a mode to select. */
    NOT_A_MODE("Off: Active isn't a mode. Press the button to speak a command."),
}

data class ModeState(
    val mode: Mode,
    val setBy: SetBy,
    /** Why the mode is Off; null while recording. */
    val cause: OffCause?,
    val mic: MicType,
    /** An external audio input is attached. The built-in mic is always OPEN. */
    val externalAttached: Boolean,
    val atMs: Long,
    /**
     * The operator's choice that a constraint has suspended, if any (lmf-adr-031). Only a guard
     * Off sets it; any operator change, a mic change or a restart clears it.
     */
    val suspended: Mode? = null,
    /** When the operator last chose a recording mode, for the restore's disclosure. */
    val choiceAtMs: Long? = null,
)

/** What the world looks like at the moment of a step. Supplied by the platform layer. */
data class Conditions(val atHome: Boolean, val storageOk: Boolean)

/**
 * Instance configuration. Everything is disabled by default (FR-016), and no mic is consented
 * to until the household says so (FR-037).
 */
data class Config(
    val passiveEnabled: Boolean = false,
    val activeEnabled: Boolean = false,
    /** Mic types Passive may run on. UNKNOWN is checked as OPEN (FR-011). */
    val consentedMics: Set<MicType> = emptySet(),
)
