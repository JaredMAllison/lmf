package lmf.voice.core

import java.util.concurrent.atomic.AtomicLong

/**
 * "At home" means the base answered recently over a non-VPN route (FR-009, wearable-adr-010),
 * not that a known Wi-Fi network is up. WireGuard reaches the base from anywhere, so an answer
 * that came over the VPN proves nothing about location and is ignored.
 *
 * Timing budget for FR-010's 60 seconds: the platform probes the base every 10 s and ticks the
 * machine every 5 s. If the base stops answering right after a success, [atHome] turns false
 * [staleAfterMs] later and the next tick forces Off: 45 + 5 = 50 s worst case.
 *
 * Times must come from a monotonic clock (Android `SystemClock.elapsedRealtime()`), never wall
 * time, which jumps when the network corrects it.
 */
class HomeTracker(private val staleAfterMs: Long = 45_000) {
    // The probe and the tick run on different threads, so the last answer is shared state.
    private val lastAnswerMs = AtomicLong(NEVER)

    /** Record a successful probe. [viaVpn] is whether the probe's network was a VPN. */
    fun baseAnswered(atMs: Long, viaVpn: Boolean) {
        if (viaVpn) return
        lastAnswerMs.accumulateAndGet(atMs, ::maxOf)
    }

    /**
     * False until the base has answered at least once. An answer newer than [nowMs] counts as
     * fresh: with a monotonic clock that only happens when a probe lands after the tick read the
     * clock, which means the base is answering.
     */
    fun atHome(nowMs: Long): Boolean {
        val last = lastAnswerMs.get()
        if (last == NEVER) return false
        return nowMs - last <= staleAfterMs
    }

    private companion object {
        const val NEVER = Long.MIN_VALUE
    }
}
