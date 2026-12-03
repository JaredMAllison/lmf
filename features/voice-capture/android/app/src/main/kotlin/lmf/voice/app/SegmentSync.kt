package lmf.voice.app

import java.io.File
import java.net.HttpURLConnection
import java.net.URL
import lmf.voice.core.SyncDecision
import lmf.voice.core.SyncRules

/**
 * Moves sealed segments to the base (FR-006). A local copy is deleted only after the base says
 * `"received": true`; anything else keeps it. Blocking; run on the network executor.
 */
class SegmentSync(private val dir: File, private val baseUrl: () -> String, private val token: () -> String) {

    /** Returns the number of segments the base confirmed (and that were deleted here). */
    fun runOnce(onQuarantine: (String, String) -> Unit): Int {
        val base = baseUrl().ifEmpty { return 0 }
        var confirmed = 0
        val sealed = dir.listFiles { f -> f.name.endsWith(".json") }?.sortedBy { it.name } ?: return 0
        for (json in sealed) {
            val id = json.name.removeSuffix(".json")
            val audio = File(dir, "$id.opus")
            if (!audio.exists()) continue
            val sha = Regex("\"sha256\": \"([0-9a-f]{64})\"").find(json.readText())?.groupValues?.get(1) ?: continue
            val audioCode = put("$base/segments/$id/audio", audio.readBytes(), sha)
            val metaCode = if (audioCode in 200..299) put("$base/segments/$id/meta", json.readBytes(), null) else null
            val received = if (metaCode in 200..299) receipt("$base/segments/$id") else null
            when (val d = SyncRules.decide(audioCode, metaCode, received)) {
                SyncDecision.Delete -> { audio.delete(); json.delete(); confirmed++ }
                SyncDecision.Retry -> if (audioCode == null) return confirmed // base unreachable: stop this pass
                is SyncDecision.Quarantine -> {
                    val q = File(dir, "quarantine").apply { mkdirs() }
                    audio.renameTo(File(q, audio.name)); json.renameTo(File(q, json.name))
                    onQuarantine(id, d.reason)
                }
            }
        }
        return confirmed
    }

    fun pendingCount(): Int = pendingIn(dir)

    companion object {
        /** Segments written but not yet confirmed by the base: one metadata file each. */
        fun pendingIn(dir: File): Int = dir.listFiles { f -> f.name.endsWith(".json") }?.size ?: 0
    }

    private fun put(url: String, body: ByteArray, sha: String?): Int? = try {
        val c = URL(url).openConnection() as HttpURLConnection
        c.instanceFollowRedirects = false // the token goes only to the configured base; a 3xx is retried
        c.requestMethod = "PUT"; c.doOutput = true
        c.connectTimeout = 5_000; c.readTimeout = 30_000
        c.setFixedLengthStreamingMode(body.size)
        c.setRequestProperty("Authorization", "Bearer ${token()}")
        if (sha != null) c.setRequestProperty("X-Sha256", sha)
        c.outputStream.use { it.write(body) }
        c.responseCode.also { c.disconnect() }
    } catch (e: Exception) { null }

    private fun receipt(url: String): Boolean? = try {
        val c = URL(url).openConnection() as HttpURLConnection
        c.instanceFollowRedirects = false
        c.connectTimeout = 5_000; c.readTimeout = 10_000
        c.setRequestProperty("Authorization", "Bearer ${token()}")
        val ok = c.responseCode == 200 && c.inputStream.bufferedReader().readText().contains("\"received\": true")
        c.disconnect(); ok
    } catch (e: Exception) { null }
}
