package lmf.voice.core

/** The words the notification and the tile show (FR-003). Pure, so it is tested. */
object ModeDisplay {
    fun title(s: ModeState): String = when (s.mode) {
        Mode.OFF -> "Voice: Off"
        Mode.PASSIVE -> "Voice: Passive, ${micName(s.mic)}"
        Mode.ACTIVE -> "Voice: Active, ${micName(s.mic)}"
    }

    fun detail(s: ModeState, atHome: Boolean): String {
        val place = if (atHome) "Home" else "Away"
        return if (s.mode == Mode.OFF) "${s.cause?.message ?: "Off."} ($place)" else "Recording. $place."
    }

    private fun micName(m: MicType) = when (m) {
        MicType.OPEN -> "open mic"
        MicType.THROAT -> "throat mic"
        MicType.UNKNOWN -> "undeclared mic"
    }
}
