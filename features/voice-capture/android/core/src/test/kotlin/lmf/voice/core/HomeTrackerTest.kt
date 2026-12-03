package lmf.voice.core

import kotlin.test.Test
import kotlin.test.assertFalse
import kotlin.test.assertTrue

class HomeTrackerTest {
    @Test fun `not home until the base has answered`() {
        assertFalse(HomeTracker().atHome(1_000))
    }

    @Test fun `home while answers are fresh, away once stale`() {
        val t = HomeTracker(staleAfterMs = 45_000)
        t.baseAnswered(10_000, viaVpn = false)
        assertTrue(t.atHome(10_000))
        assertTrue(t.atHome(55_000))
        assertFalse(t.atHome(55_001))
    }

    @Test fun `a late out-of-order answer does not move the clock back`() {
        val t = HomeTracker(staleAfterMs = 45_000)
        t.baseAnswered(50_000, viaVpn = false)
        t.baseAnswered(20_000, viaVpn = false)
        assertTrue(t.atHome(90_000))
    }

    @Test fun `a probe that lands after the tick read the clock still counts as home`() {
        // Review finding: the tick reads the clock, then the probe thread records a newer answer
        // before atHome runs. A monotonic clock can't run backwards, so this is the only way
        // "now" is behind the last answer, and it means the base is answering.
        val t = HomeTracker()
        t.baseAnswered(103_000, viaVpn = false)
        assertTrue(t.atHome(100_000))
    }

    @Test fun `an answer over the VPN is not home`() {
        // wearable-adr-010: WireGuard reaches the base from anywhere, so a VPN answer proves
        // nothing about location.
        val t = HomeTracker()
        t.baseAnswered(10_000, viaVpn = true)
        assertFalse(t.atHome(10_000))
    }

    @Test fun `a VPN answer does not keep an old home answer fresh`() {
        val t = HomeTracker(staleAfterMs = 45_000)
        t.baseAnswered(10_000, viaVpn = false)
        t.baseAnswered(50_000, viaVpn = true)
        assertFalse(t.atHome(56_000))
    }
}
