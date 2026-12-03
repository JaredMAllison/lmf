package lmf.voice.core

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertTrue

class UtteranceQueueTest {
    private val id = "20261010T120000Z-0000abcd"

    // --- the queued record: the body POST /utterance receives ---

    @Test fun `a record is the wire contract the base validates`() {
        assertEquals(
            """{"schema": 1, "id": "$id", "at_ms": 1791633600000, "verb": "capture", "text": "buy milk"}""",
            UtteranceRecord(id, 1791633600000, "capture", "buy milk").toJson(),
        )
    }

    @Test fun `spoken text is escaped so it can never break the JSON`() {
        val json = UtteranceRecord(id, 1, "unmatched", "say \"hi\" \\ then\nnext\ttab\u0001").toJson()
        assertTrue(json.endsWith(""""text": "say \"hi\" \\ then\nnext\ttab\u0001"}"""), json)
    }

    @Test fun `non-ASCII text passes through unescaped, but the line separators are escaped`() {
        val json = UtteranceRecord(id, 1, "capture", "caf\u00e9\u2028x\u2029").toJson()
        assertTrue(json.endsWith("\"text\": \"caf\u00e9\\u2028x\\u2029\"}"), json)
    }

    @Test fun `an unrecognized utterance carries empty text and nothing else is allowed`() {
        assertTrue(UtteranceRecord(id, 1, "unrecognized", "").toJson().endsWith(""""text": ""}"""))
        assertFailsWith<IllegalArgumentException> { UtteranceRecord(id, 1, "unrecognized", "x") }
        assertFailsWith<IllegalArgumentException> { UtteranceRecord(id, 1, "capture", " ") }
        assertFailsWith<IllegalArgumentException> { UtteranceRecord(id, 1, "status", "x") }
    }

    @Test fun `a record needs a real segment id`() {
        assertFailsWith<IllegalArgumentException> { UtteranceRecord("", 1, "capture", "x") }
        assertFailsWith<IllegalArgumentException> { UtteranceRecord("../x", 1, "capture", "x") }
        assertFailsWith<IllegalArgumentException> { UtteranceRecord("20261010T120000Z-0000ABCD", 1, "capture", "x") }
        UtteranceRecord(SegmentIds.make(1791633600000, 0x1234abcd), 1, "capture", "x")
    }

    @Test fun `a redirect is kept for retry, never taken as delivered`() {
        for (code in listOf(301, 302, 303, 307, 308)) assertEquals(SendOutcome.Kept, UtteranceSend.decide(code, null), "$code")
    }

    @Test fun `queue files are named by the utterance id, and a quarantined one cannot clobber its segment's metadata`() {
        assertEquals("$id.json", UtteranceFiles.queued(id))
        assertEquals("$id.utterance.json", UtteranceFiles.quarantined(id))
        assertEquals(id, UtteranceFiles.idOf("$id.json"))
        assertEquals(null, UtteranceFiles.idOf("$id.json.tmp"))
    }

    // --- what one send attempt decides ---

    @Test fun `created or exists is delivered, with the base's forwarded flag`() {
        assertEquals(SendOutcome.Delivered(forwarded = true),
            UtteranceSend.decide(201, """{"id": "$id", "result": "created", "forwarded": true}"""))
        assertEquals(SendOutcome.Delivered(forwarded = false),
            UtteranceSend.decide(200, """{"result":"exists","forwarded":false}"""))
    }

    @Test fun `the base saying its inbox forwarding is off is carried, and its absence means on`() {
        assertEquals(SendOutcome.Delivered(forwarded = false, inboxForwarding = false),
            UtteranceSend.decide(201, """{"result": "created", "forwarded": false, "inbox_forwarding": false}"""))
        assertEquals(SendOutcome.Delivered(forwarded = true, inboxForwarding = true),
            UtteranceSend.decide(201, """{"forwarded": true, "inbox_forwarding": true}"""))
        assertEquals(SendOutcome.Delivered(forwarded = false, inboxForwarding = true),
            UtteranceSend.decide(200, """{"forwarded": false}"""))
    }

    @Test fun `a base with forwarding off says so instead of promising Marlin`() {
        assertEquals("Saved on the base. Inbox forwarding is off there.",
            UtteranceReplies.afterSend("capture", SendOutcome.Delivered(forwarded = false, inboxForwarding = false)))
    }

    @Test fun `a delivered answer without the flag counts as not forwarded`() {
        assertEquals(SendOutcome.Delivered(forwarded = false), UtteranceSend.decide(201, "garbage"))
        assertEquals(SendOutcome.Delivered(forwarded = false), UtteranceSend.decide(200, null))
    }

    @Test fun `invalid or conflicting is quarantined, never retried`() {
        assertTrue(UtteranceSend.decide(400, """{"error": "x"}""") is SendOutcome.Quarantined)
        assertTrue(UtteranceSend.decide(409, null) is SendOutcome.Quarantined)
    }

    @Test fun `a bad token, a server error or no answer keeps it for the next pass`() {
        assertEquals(SendOutcome.Kept, UtteranceSend.decide(401, null))
        assertEquals(SendOutcome.Kept, UtteranceSend.decide(500, null))
        assertEquals(SendOutcome.Kept, UtteranceSend.decide(null, null))
    }

    // --- the spoken reply after the immediate send (FR-030: the queue is announced) ---

    @Test fun `forwarded replies name the verb`() {
        val ok = SendOutcome.Delivered(forwarded = true)
        assertEquals("Captured.", UtteranceReplies.afterSend("capture", ok))
        assertEquals("Saved your question to the inbox. I can't answer questions yet.", UtteranceReplies.afterSend("query", ok))
        assertEquals("Captured to the inbox.", UtteranceReplies.afterSend("unmatched", ok))
    }

    @Test fun `held on the base or on the phone says where it is waiting`() {
        assertEquals("Saved on the base. It goes to the inbox when Marlin answers.",
            UtteranceReplies.afterSend("capture", SendOutcome.Delivered(forwarded = false)))
        assertEquals("Saved on the phone. It goes to the inbox when the base answers.",
            UtteranceReplies.afterSend("query", SendOutcome.Kept))
    }

    @Test fun `a refused utterance says it is kept aside, not that it will be sent`() {
        assertEquals("The base refused it. It's kept aside on the phone.",
            UtteranceReplies.afterSend("capture", SendOutcome.Quarantined("x")))
    }
}
