package lmf.voice.core

/**
 * "At home" means the base answered recently (FR-009), not that a known Wi-Fi network is up.
 *
 * Timing budget for FR-010's 60 seconds: the platform probes the base every 10 s and ticks the
 * machine every 5 s. If the base stops answering right after a success, [atHome] turns false
 * [staleAfterMs] later and the next tick forces Off: 45 + 5 = 50 s worst case.
 *
 * Times must come from a monotonic clock (Android `SystemClock.elapsedRealtime()`), never wall
 * time, which jumps when the network corrects it.
 */
class HomeTracker(private val staleAfterMs: Long = 45_000) {
    private var lastAnswerMs: Long? = null

    fun baseAnswered(atMs: Long) {
        lastAnswerMs = maxOf(lastAnswerMs ?: atMs, atMs)
    }

    /** False until the base has answered at least once; false if the clock runs backwards. */
    fun atHome(nowMs: Long): Boolean {
        val last = lastAnswerMs ?: return false
        return nowMs - last in 0..staleAfterMs
    }
}
