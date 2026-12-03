package lmf.voice.core

/** What an utterance asks for (FR-028). Parsed from the recognizer's top guess only. */
sealed interface Verb {
    data class Capture(val text: String) : Verb
    data object Status : Verb
    data object Time : Verb
    data object Map : Verb
    data object Task : Verb
    data object Elaborate : Verb
    /** PASSIVE or OFF only: Active is not a mode. */
    data class SetMode(val mode: Mode) : Verb
    data class Query(val text: String) : Verb
    /** Heard, but not a command. Kept, never executed (FR-029). */
    data class Unmatched(val text: String) : Verb
}

/**
 * Turns what the recognizer heard into a [Verb]. Only the top guess is ever passed in: an
 * alternate is never executed speculatively (FR-028). A keyword inside a sentence is not a verb.
 */
object VerbParser {
    private val fillers = setOf("uh", "um", "er", "ah", "okay", "ok", "hey", "so")

    private val prefix = Regex(
        "^\\s*(?:(?:${fillers.joinToString("|")})\\b[\\s,.:;!?-]*)*(capture|query)\\b\\s*[:;,.-]?\\s*(.*)$",
        setOf(RegexOption.IGNORE_CASE, RegexOption.DOT_MATCHES_ALL),
    )

    fun parse(heard: String): Verb {
        val original = heard.trim()
        if (original.isEmpty()) return Verb.Unmatched("")
        when (normalize(original)) {
            "status" -> return Verb.Status
            "time", "what time is it", "whats the time" -> return Verb.Time
            "map" -> return Verb.Map
            "task", "next task", "whats next" -> return Verb.Task
            "elaborate" -> return Verb.Elaborate
            "mode passive" -> return Verb.SetMode(Mode.PASSIVE)
            "mode off" -> return Verb.SetMode(Mode.OFF)
        }
        val m = prefix.matchEntire(original)
        if (m != null) {
            val text = m.groupValues[2].trim()
            if (text.isNotEmpty()) {
                return if (m.groupValues[1].lowercase() == "capture") Verb.Capture(text) else Verb.Query(text)
            }
        }
        return Verb.Unmatched(original)
    }

    /** Lowercase, apostrophes (straight and the recognizer's curly U+2018/U+2019) dropped, other punctuation to spaces, spaces collapsed, leading fillers removed. */
    private fun normalize(s: String): String =
        s.lowercase().replace(Regex("['\\u2018\\u2019]"), "").replace(Regex("[^a-z0-9 ]"), " ")
            .split(' ').filter { it.isNotEmpty() }
            .dropWhile { it in fillers }
            .joinToString(" ")
}

/**
 * Remembers the last Map or Task reply so "elaborate" has something to elaborate on (O3). Any
 * other verb clears it, so a stale answer is never elaborated.
 */
class Followup {
    private var last: Verb? = null
    private var atMs = 0L

    fun note(verb: Verb, atMs: Long) {
        if (verb == Verb.Map || verb == Verb.Task) { last = verb; this.atMs = atMs } else last = null
    }

    /** The Map or Task reply to elaborate, if one was given within [ELABORATE_WINDOW_MS]. */
    fun target(atMs: Long): Verb? = last?.takeIf { atMs - this.atMs <= ELABORATE_WINDOW_MS }

    companion object { const val ELABORATE_WINDOW_MS = 60_000L }
}
