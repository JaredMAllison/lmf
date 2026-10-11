package lmf.voice.app

import android.util.Log
import java.io.File
import java.util.concurrent.atomic.AtomicInteger
import java.net.HttpURLConnection
import java.net.URL
import lmf.voice.core.SendOutcome
import lmf.voice.core.UtteranceFiles
import lmf.voice.core.UtteranceRecord
import lmf.voice.core.UtteranceSend

/**
 * The phone's queue of inbox-bound utterances (FR-030). Each is `<id>.json` in [dir], written
 * atomically before any send, and deleted only once the base holds it. A refused one moves to
 * [quarantine] beside refused segments, so it counts as kept aside.
 *
 * Blocking and not thread-safe: the service runs every call on one executor, so an immediate
 * send and a retry pass never race over the same file.
 */
class UtteranceSync(
    private val dir: File,
    private val quarantine: File,
    private val baseUrl: () -> String,
    private val token: () -> String,
) {
    /** Write [record] to the queue: a temp file renamed into place, so a crash never leaves half a line. */
    fun enqueue(record: UtteranceRecord): File {
        dir.mkdirs()
        val file = File(dir, UtteranceFiles.queued(record.id))
        val tmp = File(dir, file.name + ".tmp")
        tmp.writeText(record.toJson())
        check(tmp.renameTo(file)) { "could not queue utterance ${record.id}" }
        return file
    }

    /**
     * Refused files that could not be moved aside. Kept in the queue, but not re-sent or re-alerted
     * for the rest of this run: one alert, not one every 30 s.
     */
    private val unmovable = mutableSetOf<String>()

    /**
     * Immediate sends waiting behind this executor (any thread). A retry pass yields between files
     * while one waits, so a spoken reply never queues behind a backlog (the 20 s reply budget).
     */
    val immediateWaiting = AtomicInteger()

    /** One attempt for one queued file; acts on the outcome (delete, keep, or move aside). */
    fun send(file: File, onQuarantine: (String, String) -> Unit): SendOutcome {
        val id = UtteranceFiles.idOf(file.name) ?: return SendOutcome.Kept
        val base = baseUrl().ifEmpty { return SendOutcome.Kept }
        val (status, body) = post("$base/utterance", file)
        val outcome = UtteranceSend.decide(status, body)
        when (outcome) {
            is SendOutcome.Delivered -> file.delete()
            SendOutcome.Kept -> {}
            is SendOutcome.Quarantined -> {
                quarantine.mkdirs()
                if (!file.renameTo(File(quarantine, UtteranceFiles.quarantined(id)))) {
                    Log.w(TAG, "utterance $id: refused, and could not be moved aside; kept in the queue")
                    unmovable += id
                }
                onQuarantine(id, outcome.reason)
            }
        }
        return outcome
    }

    /** Retry everything queued, oldest first. Stops at the first unanswered send: the base is away. */
    fun runOnce(onQuarantine: (String, String) -> Unit) {
        if (baseUrl().isEmpty()) return
        for (file in queued()) {
            if (immediateWaiting.get() > 0) return // the next pass picks up the rest
            if (UtteranceFiles.idOf(file.name) in unmovable) continue
            if (send(file, onQuarantine) == SendOutcome.Kept) return
        }
    }

    fun pendingCount(): Int = queued().size

    private fun queued(): List<File> =
        dir.listFiles { f -> UtteranceFiles.idOf(f.name) != null }?.sortedBy { it.name } ?: emptyList()

    /**
     * (status, body), or (null, null) with no answer or an unreadable file. The body of an error
     * status is not read. Short timeouts: the spoken reply waits on the immediate send.
     */
    private fun post(url: String, file: File): Pair<Int?, String?> = try {
        val body = file.readBytes()
        val c = URL(url).openConnection() as HttpURLConnection
        try {
            // A redirected POST would come back a GET whose 200 deletes the only copy, and the
            // token must travel only to the configured base: a 3xx is kept for retry.
            c.instanceFollowRedirects = false
            c.requestMethod = "POST"; c.doOutput = true
            c.connectTimeout = 3_000; c.readTimeout = 5_000
            c.setFixedLengthStreamingMode(body.size)
            c.setRequestProperty("Authorization", "Bearer ${token()}")
            c.setRequestProperty("Content-Type", "application/json")
            c.outputStream.use { it.write(body) }
            val code = c.responseCode
            code to (if (code in 200..299) c.inputStream.bufferedReader().readText() else null)
        } finally {
            c.disconnect()
        }
    } catch (e: Exception) {
        null to null
    }

    private companion object { const val TAG = "VoicePtt" }
}
