package lmf.voice.core

/** Numbers that shape one push-to-talk utterance (FR-031, O2). */
object UtterancePolicy {
    /** Frame RMS at or above this is speech. Throat voice measured -17 to -35 dBFS; a held button -101.5. */
    const val SPEECH_DBFS = -45.0
    const val END_SILENCE_MS = 1_500L
    const val MAX_MS = 30_000L
    const val RECOGNIZE_TIMEOUT_MS = 5_000L
    /** Mirrors AssistActivity's deadline: it measures stalls (time since the last [UEvent.Progress]), not length. */
    const val RESPOND_STALL_MS = 20_000L
}

sealed interface UEvent {
    val atMs: Long
    data class Press(override val atMs: Long) : UEvent
    /** One per 20 ms frame. */
    data class Level(val dbfs: Double, override val atMs: Long) : UEvent
    /** The final recognizer result; null means an error or nothing heard. */
    data class Heard(val text: String?, override val atMs: Long) : UEvent
    /** The reply is still moving (a spoken item started): re-arms the RESPONDING stall clock. */
    data class Progress(override val atMs: Long) : UEvent
    /** The reply finished being spoken. */
    data class Spoken(override val atMs: Long) : UEvent
    data class Tick(override val atMs: Long) : UEvent
}

sealed interface UEffect {
    data object OpenInput : UEffect
    data object CloseInput : UEffect
    data object StartRecognizer : UEffect
    data object FinishRecognizer : UEffect
    data object CancelRecognizer : UEffect
    /** The app performs it, speaks the reply, then sends [UEvent.Spoken]. */
    data class Act(val verb: Verb) : UEffect
    /** The app keeps the audio, queues an inbox line, says so, then sends [UEvent.Spoken]. */
    data object Unrecognized : UEffect
    data object StopSpeaking : UEffect
}

/**
 * One push-to-talk utterance from press to spoken reply (FR-031, FR-032). Pure: the app feeds it
 * events and performs the returned effects in order. An event a phase does not use is ignored.
 */
class UtteranceSession {
    enum class Phase { IDLE, LISTENING, RECOGNIZING, RESPONDING }

    var phase = Phase.IDLE
        private set
    private var startedMs = 0L
    private var lastSpeechMs: Long? = null
    private var enteredMs = 0L

    fun on(e: UEvent): List<UEffect> = when (phase) {
        Phase.IDLE -> if (e is UEvent.Press) {
            phase = Phase.LISTENING; startedMs = e.atMs; lastSpeechMs = null
            listOf(UEffect.OpenInput, UEffect.StartRecognizer)
        } else NONE
        Phase.LISTENING -> listening(e)
        Phase.RECOGNIZING -> recognizing(e)
        Phase.RESPONDING -> responding(e)
    }

    private fun listening(e: UEvent): List<UEffect> {
        if (e is UEvent.Level && e.dbfs >= UtterancePolicy.SPEECH_DBFS) lastSpeechMs = e.atMs
        return when (e) {
            is UEvent.Press -> endListening(e.atMs)
            is UEvent.Level, is UEvent.Tick -> {
                val spoke = lastSpeechMs
                // Silence before any speech never ends it early: only the cap does.
                val quietLongEnough = spoke != null && e.atMs - spoke >= UtterancePolicy.END_SILENCE_MS
                if (quietLongEnough || e.atMs - startedMs >= UtterancePolicy.MAX_MS) endListening(e.atMs) else NONE
            }
            else -> NONE
        }
    }

    private fun endListening(atMs: Long): List<UEffect> {
        phase = Phase.RECOGNIZING; enteredMs = atMs
        return listOf(UEffect.CloseInput, UEffect.FinishRecognizer)
    }

    private fun recognizing(e: UEvent): List<UEffect> = when {
        e is UEvent.Heard -> {
            phase = Phase.RESPONDING; enteredMs = e.atMs
            if (e.text.isNullOrBlank()) listOf(UEffect.Unrecognized) else listOf(UEffect.Act(VerbParser.parse(e.text)))
        }
        e is UEvent.Tick && e.atMs - enteredMs >= UtterancePolicy.RECOGNIZE_TIMEOUT_MS -> {
            phase = Phase.RESPONDING; enteredMs = e.atMs
            listOf(UEffect.CancelRecognizer, UEffect.Unrecognized)
        }
        // The operator abandoned it; the audio segment is still kept, and nothing new starts.
        e is UEvent.Press -> { phase = Phase.IDLE; listOf(UEffect.CancelRecognizer) }
        else -> NONE
    }

    private fun responding(e: UEvent): List<UEffect> = when {
        // Barge-in (FR-032): stop at once and start nothing.
        e is UEvent.Press -> { phase = Phase.IDLE; listOf(UEffect.StopSpeaking) }
        e is UEvent.Spoken -> { phase = Phase.IDLE; NONE }
        // Entering RESPONDING counts as progress (enteredMs); each spoken item re-arms it.
        e is UEvent.Progress -> { enteredMs = e.atMs; NONE }
        e is UEvent.Tick && e.atMs - enteredMs >= UtterancePolicy.RESPOND_STALL_MS -> { phase = Phase.IDLE; listOf(UEffect.StopSpeaking) }
        else -> NONE
    }

    private companion object { val NONE = emptyList<UEffect>() }
}

/** Whether an utterance may start. Only the instance switch and storage: the press is the consent act (O1). */
object UtteranceGate {
    fun refusal(cfg: Config, storageOk: Boolean): String? = when {
        !cfg.activeEnabled -> "Push-to-talk isn't enabled for this instance."
        !storageOk -> "Can't listen: phone storage is full."
        else -> null
    }
}

/** What an utterance sends to the inbox, as (wire verb, text). The base formats the final line. */
object InboxLine {
    fun forVerb(verb: Verb, segmentId: String): Pair<String, String>? = when (verb) {
        is Verb.Capture -> "capture" to verb.text
        is Verb.Query -> "query" to verb.text
        is Verb.Unmatched -> "unmatched" to verb.text
        else -> null
    }
}
