package lmf.voice.core

import kotlin.math.log10
import kotlin.math.sqrt

/** How loud a captured frame is. Feeds [UEvent.Level], which ends an utterance on silence. */
object Levels {
    /** Digital silence and empty frames. Below the quietest real reading (a held button, -101.5). */
    const val FLOOR_DBFS = -120.0

    /** RMS of 16-bit PCM relative to full scale (32768), in dB, never below [FLOOR_DBFS]. */
    fun dbfs(frame: ShortArray): Double {
        if (frame.isEmpty()) return FLOOR_DBFS
        var sum = 0.0
        for (s in frame) sum += s.toDouble() * s
        val rms = sqrt(sum / frame.size) / 32768.0
        return if (rms <= 0.0) FLOOR_DBFS else maxOf(FLOOR_DBFS, 20 * log10(rms))
    }
}

/** One section of the cockpit's `/api/map` (`{"id", "text", ...}`). */
data class MapSection(val id: String, val text: String)

/** The `task` verb: the map's `next_up` section, read from the same `/api/map` response. */
object NextUp {
    const val UNKNOWN = "Next up is unknown: the cockpit isn't answering."

    fun words(fetch: Fetch, sections: List<MapSection>): String =
        sections.takeIf { fetch == Fetch.OK }?.firstOrNull { it.id == "next_up" }?.text?.takeIf { it.isNotBlank() } ?: UNKNOWN
}

/** The reply to "mode passive" / "mode off", read after the controller has acted. */
object ModeReply {
    /**
     * [after] is the state once the select (and any capture failure it caused) has been applied;
     * [refusal] is the controller's refusal message if it refused.
     */
    fun say(requested: Mode, after: ModeState, refusal: String?): String = when {
        requested == Mode.OFF -> "Off."
        after.mode == requested -> "Passive on."
        else -> refusal ?: after.cause?.message ?: OffCause.CAPTURE_FAILED.message
    }
}
