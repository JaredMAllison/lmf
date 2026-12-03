package lmf.voice.core

import java.time.LocalTime
import java.time.OffsetDateTime
import java.time.ZonedDateTime
import java.time.format.DateTimeFormatter
import java.time.format.DateTimeParseException
import java.time.temporal.ChronoUnit
import java.util.Locale

/*
 * The day map, phone side (specs/004-voice-capture-stage0/2026-10-01-day-map-phone-design.md).
 * Everything here decides what to SAY; nothing here touches Android. The app layer fetches,
 * caches, speaks and listens.
 */

/** What the phone knows about itself. `state` is null when the capture agent isn't running. */
data class LiveStatus(val state: ModeState?, val atHome: Boolean, val waiting: Int, val keptAside: Int)

/** The phone's own first sentence, always live, never cached. */
object LiveLine {
    fun text(s: LiveStatus): String {
        val st = s.state ?: return "Voice capture isn't running."
        val mode = st.mode.name.lowercase().replaceFirstChar { it.uppercase() }
        // Wording: operator, 2026-10-01 ("Mode is _. _ [segments] kept aside.").
        val parts = mutableListOf("Mode is $mode, ${if (s.atHome) "home" else "away"}.")
        if (s.waiting > 0) parts += "${s.waiting} ${if (s.waiting == 1) "segment" else "segments"} waiting to sync."
        if (s.keptAside > 0) parts += "${s.keptAside} ${if (s.keptAside == 1) "segment" else "segments"} kept aside."
        return parts.joinToString(" ")
    }

    /** The `status` Quickhack: the live line plus the declared mic. */
    fun status(s: LiveStatus): String {
        val st = s.state ?: return text(s)
        return "${text(s)} ${ModeDisplay.micName(st.mic).replaceFirstChar { it.uppercase() }}."
    }
}

/** A map as the cockpit served it: its text and when the cockpit built it (ISO-8601 with offset). */
data class MapText(val text: String, val generatedAt: String)

/** How the fetch went. REFUSED = the cockpit answered 401. UNCONFIGURED = no cockpit address is set. */
enum class Fetch { OK, UNREACHABLE, REFUSED, UNCONFIGURED }

/** A cached map is always spoken with its age first, and never refused for being old. */
object MapPhrasing {
    fun none() = "No map yet; the host hasn't answered since the app started."

    fun aged(text: String, generatedAt: String, now: ZonedDateTime, clock24: Boolean) = "${stamp(generatedAt, now, clock24)}: $text"

    /** "From 7:40 this morning", "From yesterday at 6:20 PM", "This map is 9 days old", or "From an unknown time". */
    fun stamp(generatedAt: String, now: ZonedDateTime, clock24: Boolean): String {
        val at = try {
            OffsetDateTime.parse(generatedAt).atZoneSameInstant(now.zone)
        } catch (e: DateTimeParseException) {
            return "From an unknown time"
        }
        val days = ChronoUnit.DAYS.between(at.toLocalDate(), now.toLocalDate())
        return when {
            days <= 0 -> "From ${clock(at.toLocalTime(), clock24, withPeriod = false)} ${partOfDay(at.hour)}"
            days == 1L -> "From yesterday at ${clock(at.toLocalTime(), clock24, withPeriod = true)}"
            else -> "This map is $days days old"
        }
    }

    private fun partOfDay(hour: Int) = when {
        hour < 12 -> "this morning"
        hour < 17 -> "this afternoon"
        else -> "this evening"
    }
}

/** Fresh, cached, or nothing: the words `map` speaks after the live line. */
object MapSpeech {
    /**
     * `live` is the phone's live line, given for a brief and omitted for verbose. When the map is
     * cached, its stamp leads everything, so the age is heard first (operator, 2026-10-01: "I would
     * want the timestamp at the very beginning"); the live line itself is always current.
     */
    fun words(fetch: Fetch, fresh: MapText?, cached: MapText?, now: ZonedDateTime, clock24: Boolean, verbose: Boolean, live: String = ""): String {
        val lead = if (live.isEmpty()) "" else "$live "
        if (fetch == Fetch.OK && fresh != null) return lead + fresh.text
        // A missing setting is named as one: "the host hasn't answered" would send the operator to the wrong fix.
        if (fetch == Fetch.UNCONFIGURED && cached == null) return lead + "No cockpit address is set; add it in Voice capture's settings."
        val reason = when (fetch) {
            Fetch.REFUSED -> "The cockpit refused the login. "
            Fetch.UNCONFIGURED -> "No cockpit address is set. "
            else -> ""
        }
        if (cached != null) {
            val stamp = MapPhrasing.stamp(cached.generatedAt, now, clock24)
            return if (live.isEmpty()) "$reason$stamp: ${cached.text}" else "$stamp. $reason$lead${cached.text}"
        }
        return lead + reason + if (verbose) "No longer version cached." else MapPhrasing.none()
    }
}

/** The commands the side-button hold can run. Only those that need no microphone, for now. */
object Quickhacks {
    const val DEFAULT = "map"
    val names = listOf("map", "status", "time")

    /** An unknown or empty slot runs `map`, so the hold always says something. */
    fun resolve(slot: String?): String = slot?.trim()?.lowercase()?.takeIf { it in names } ?: DEFAULT
}

object TimePhrasing {
    fun say(t: LocalTime, clock24: Boolean) = "It's ${clock(t, clock24, withPeriod = true)}."
}

/**
 * Whether the "elaborate" window may open. Never while capture is recording: two captures compete
 * for the mic, and Passive would silently record a gap (wearable-adr-003 forbids silent degradation).
 */
object ElaborateGate {
    fun mayListen(captureMode: Mode?, micGranted: Boolean, recognizerAvailable: Boolean): Boolean =
        micGranted && recognizerAvailable && (captureMode == null || captureMode == Mode.OFF)
}

/** Whether the recogniser heard "elaborate". It returns several guesses; any one is enough. */
object ElaborateMatcher {
    private val fillers = setOf("uh", "um", "er", "ah", "okay", "ok", "please")

    fun matches(heard: List<String>): Boolean = heard.any { guess ->
        guess.lowercase().replace(Regex("[^a-z' ]"), " ").split(' ')
            .filter { it.isNotBlank() && it !in fillers } == listOf("elaborate")
    }
}

/**
 * Items to speak with a pause between them (operator, 2026-10-01): each sentence, and each entry
 * of a "; " list. A full stop splits only when a space follows, so "kp.org)" stays whole.
 */
object SpeechChunks {
    fun split(text: String): List<String> =
        text.split(Regex("(?<=[.!?])\\s+|;\\s+")).map { it.trim() }.filter { it.isNotEmpty() }
}

/** "7:42", "7:42 PM" or "19:42". With the period omitted when the sentence already says it. */
internal fun clock(t: LocalTime, clock24: Boolean, withPeriod: Boolean): String = when {
    clock24 -> t.format(DateTimeFormatter.ofPattern("H:mm"))
    withPeriod -> t.format(DateTimeFormatter.ofPattern("h:mm a", Locale.US))
    else -> t.format(DateTimeFormatter.ofPattern("h:mm"))
}
