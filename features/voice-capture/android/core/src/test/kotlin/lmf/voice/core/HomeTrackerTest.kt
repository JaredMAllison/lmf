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
        t.baseAnswered(10_000)
        assertTrue(t.atHome(10_000))
        assertTrue(t.atHome(55_000))
        assertFalse(t.atHome(55_001))
    }

    @Test fun `a late out-of-order answer does not move the clock back`() {
        val t = HomeTracker(staleAfterMs = 45_000)
        t.baseAnswered(50_000)
        t.baseAnswered(20_000)
        assertTrue(t.atHome(90_000))
    }

    @Test fun `a clock that runs backwards reads as away`() {
        // Conservative: when in doubt, the open mic is not allowed.
        val t = HomeTracker()
        t.baseAnswered(100_000)
        assertFalse(t.atHome(99_999))
    }
}
