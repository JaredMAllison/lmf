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
        if (mode == Mode.PASSIVE) {
            // FR-037: consent is per mic type; an undeclared mic is held to the open mic's (FR-011).
            // The undeclared case gets its own cause: the fix is declaring, not the open-mic switch.
            if (mic == MicType.UNKNOWN && MicType.OPEN !in cfg.consentedMics) return OffCause.MIC_UNDECLARED
            if (mic != MicType.UNKNOWN && mic !in cfg.consentedMics) return OffCause.MIC_NOT_CONSENTED
        }
        if (!c.storageOk) return OffCause.STORAGE_FULL
        if (c.atHome) return null
        return when (mic) {
            MicType.THROAT -> null
            MicType.UNKNOWN -> OffCause.UNKNOWN_MIC // FR-011
            MicType.OPEN -> OffCause.AWAY_FROM_HOME // FR-010
        }
    }
}
