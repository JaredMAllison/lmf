package lmf.voice.core

/**
 * One inbox-bound utterance waiting on the phone (FR-030): the exact body `POST /utterance`
 * receives (base/voice_base/utterances.py). [id] is the utterance's audio segment id, [atMs] the
 * wall-clock press time. Pure: the app writes it to a file and sends the file as is.
 */
data class UtteranceRecord(val id: String, val atMs: Long, val verb: String, val text: String) {
    init {
        require(ID.matches(id)) { "id must be a segment id" }
        require(verb in VERBS) { "verb must be one of $VERBS" }
        // The base's own rule: unrecognized carries no text, everything else carries some.
        require(if (verb == "unrecognized") text.isEmpty() else text.isNotBlank()) { "text does not fit verb $verb" }
    }

    /** The id is validated hex and the verb an enum value, so only the spoken text needs escaping. */
    fun toJson(): String =
        """{"schema": 1, "id": "$id", "at_ms": $atMs, "verb": "$verb", "text": "${escape(text)}"}"""

    private companion object {
        val VERBS = setOf("capture", "query", "unmatched", "unrecognized")
        /** SegmentIds.make's format: the utterance shares its audio segment's id, and names a file. */
        val ID = Regex("\\d{8}T\\d{6}Z-[0-9a-f]{8}")

        /** JSON string escaping. U+2028/2029 are escaped too: legal JSON, but they break JavaScript readers. */
        fun escape(s: String): String = buildString {
            for (c in s) when {
                c == '"' -> append("\\\"")
                c == '\\' -> append("\\\\")
                c == '\n' -> append("\\n")
                c == '\r' -> append("\\r")
                c == '\t' -> append("\\t")
                c < ' ' || c == '\u2028' || c == '\u2029' -> append("\\u%04x".format(c.code))
                else -> append(c)
            }
        }
    }
}

/** File names for the utterance queue (`filesDir/utterances/`) and for one kept aside. */
object UtteranceFiles {
    fun queued(id: String) = "$id.json"

    /**
     * In `segments/quarantine/`, beside segments. The utterance shares its audio segment's id, so
     * a plain `<id>.json` there would overwrite that segment's quarantined metadata.
     */
    fun quarantined(id: String) = "$id.utterance.json"

    /** The id of a queued file, or null for anything else (a half-written `.json.tmp`). */
    fun idOf(name: String): String? = if (name.endsWith(".json")) name.removeSuffix(".json") else null
}

/** What one `POST /utterance` attempt means for the queued file. */
sealed interface SendOutcome {
    /**
     * The base holds it: delete the local file. [forwarded]: Marlin's inbox already has the line.
     * [inboxForwarding]: false when the base says it doesn't forward at all, so the line won't
     * reach the inbox by waiting. An older base that doesn't say counts as forwarding.
     */
    data class Delivered(val forwarded: Boolean, val inboxForwarding: Boolean = true) : SendOutcome
    /** Transient (no answer, bad token, server error): keep it and retry on the next sync pass. */
    data object Kept : SendOutcome
    /** The base refused it and retrying won't help: move it aside and tell the operator. */
    data class Quarantined(val reason: String) : SendOutcome
}

object UtteranceSend {
    private val FORWARDED = Regex("\"forwarded\"\\s*:\\s*true\\b")
    private val FORWARDING_OFF = Regex("\"inbox_forwarding\"\\s*:\\s*false\\b")

    /** [status]: the HTTP status, null if there was no answer. [body]: the response body, if read. */
    fun decide(status: Int?, body: String?): SendOutcome = when (status) {
        200, 201 -> SendOutcome.Delivered(
            forwarded = body != null && FORWARDED.containsMatchIn(body),
            inboxForwarding = body == null || !FORWARDING_OFF.containsMatchIn(body),
        )
        400 -> SendOutcome.Quarantined("the base refused this utterance as invalid")
        409 -> SendOutcome.Quarantined("the base already holds a different utterance with this id")
        else -> SendOutcome.Kept // 3xx (never followed) and 401 included: a token problem is fixable, never lose the line over it
    }
}

/** What an utterance says back. Wording: plan 7, Task 5. */
object UtteranceReplies {
    const val UNRECOGNIZED = "Couldn't make that out. The audio is kept."
    const val NOTHING_TO_ELABORATE = "Nothing to elaborate on."

    /** The reply after one immediate send of an inbox-bound utterance (FR-030: the queue is announced). */
    fun afterSend(verb: String, outcome: SendOutcome): String = when (outcome) {
        is SendOutcome.Delivered -> if (!outcome.forwarded) {
            if (outcome.inboxForwarding) "Saved on the base. It goes to the inbox when Marlin answers."
            else "Saved on the base. Inbox forwarding is off there."
        } else when (verb) {
            "capture" -> "Captured."
            "query" -> "Saved your question to the inbox. I can't answer questions yet."
            else -> "Captured to the inbox."
        }
        SendOutcome.Kept -> "Saved on the phone. It goes to the inbox when the base answers."
        is SendOutcome.Quarantined -> "The base refused it. It's kept aside on the phone."
    }
}
