package lmf.voice.core

/**
 * The legal and consent line from wearable-adr-008, as a pure function.
 * It never chooses a mode; it only says whether a mode may run.
 */
object Guard {
    /** Null if [mode] may run with [mic] under [c] and [cfg]; otherwise the reason it may not. */
    fun refusal(mode: Mode, mic: MicType, c: Conditions, cfg: Config): OffCause? {
        if (mode == Mode.OFF) return null
        val enabled = if (mode == Mode.PASSIVE) cfg.passiveEnabled else cfg.activeEnabled
        if (!enabled) return OffCause.DISABLED
        if (!c.storageOk) return OffCause.STORAGE_FULL
        if (c.atHome) return null
        return when (mic) {
            MicType.THROAT -> null
            MicType.UNKNOWN -> OffCause.UNKNOWN_MIC // FR-011
            MicType.OPEN -> OffCause.AWAY_FROM_HOME // FR-010
        }
    }
}
