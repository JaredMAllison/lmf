package lmf.voice.core

/** The words the notification and the tile show (FR-003). Pure, so it is tested. */
object ModeDisplay {
    fun title(s: ModeState): String = when (s.mode) {
        // A declared external mic is named even while Off, so a declaration shows its result.
        Mode.OFF -> if (s.externalAttached && s.mic != MicType.UNKNOWN) "Voice: Off, ${micName(s.mic)}" else "Voice: Off"
        Mode.PASSIVE -> "Voice: Passive, ${micName(s.mic)}"
        Mode.ACTIVE -> "Voice: Active, ${micName(s.mic)}"
    }

    fun detail(s: ModeState, atHome: Boolean): String {
        val place = if (atHome) "Home" else "Away"
        if (s.mode != Mode.OFF) return "Recording. $place."
        val resumes = s.suspended?.let { m ->
            val name = m.name.lowercase().replaceFirstChar { it.uppercase() }
            when (s.cause) {
                OffCause.STORAGE_FULL -> " $name resumes when there's space."
                OffCause.DISABLED -> " $name resumes when it's re-enabled."
                OffCause.MIC_NOT_CONSENTED -> " $name resumes when the mic is allowed."
                // Declaring cancels the suspension (FR-036), so only the open-mic consent brings it back.
                OffCause.MIC_UNDECLARED -> " $name resumes if the open mic is allowed."
                else -> " $name resumes when the base answers."
            }
        } ?: ""
        return "${s.cause?.message ?: "Off."}$resumes ($place)"
    }

    fun micName(m: MicType) = when (m) {
        MicType.OPEN -> "open mic"
        MicType.THROAT -> "throat mic"
        MicType.UNKNOWN -> "undeclared mic"
    }
}
