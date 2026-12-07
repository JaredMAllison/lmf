package lmf.voice.core

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull

class BaseWatchTest {
    private val down = BaseWatch.DOWN
    private val back = BaseWatch.BACK

    /** Feed (answered, network, atMs) probes; return every non-null line with its time. */
    private fun run(w: BaseWatch, vararg probes: Triple<Boolean, String?, Long>, viaVpn: Boolean = false) =
        probes.mapNotNull { (ok, net, at) -> w.observe(ok, net, viaVpn, at)?.let { at to it } }

    @Test fun `lines can be named for the instance`() {
        val w = BaseWatch(downAfterMs = 1, downLine = "Marlin base isn't answering.", backLine = "Marlin base is back.")
        w.observe(true, "a", false, 0); w.observe(false, "a", false, 1)
        assertEquals("Marlin base isn't answering.", w.observe(false, "a", false, 2))
        assertEquals("Marlin base is back.", w.observe(true, "a", false, 3))
    }

    @Test fun `default lines carry no instance name`() {
        assertEquals("The base isn't answering.", BaseWatch.DOWN)
        assertEquals("The base is back.", BaseWatch.BACK)
    }

    @Test fun `silent while answering`() {
        assertEquals(emptyList(), run(BaseWatch(), Triple(true, "a", 0), Triple(true, "a", 10_000)))
    }

    @Test fun `sustained failure on the same network speaks once`() {
        val w = BaseWatch(downAfterMs = 180_000)
        w.observe(true, "a", false, 0)
        assertNull(w.observe(false, "a", false, 10_000))
        assertNull(w.observe(false, "a", false, 189_999))
        assertEquals(down, w.observe(false, "a", false, 190_000))
        assertNull(w.observe(false, "a", false, 200_000))
    }

    @Test fun `back after down speaks once`() {
        val w = BaseWatch(downAfterMs = 180_000)
        val lines = run(w, Triple(true, "a", 0), Triple(false, "a", 10_000), Triple(false, "a", 190_000),
            Triple(true, "a", 200_000), Triple(true, "a", 210_000))
        assertEquals(listOf(190_000L to down, 200_000L to back), lines)
    }

    @Test fun `never answered never speaks`() {
        val w = BaseWatch(downAfterMs = 180_000)
        assertEquals(emptyList(), run(w, Triple(false, "a", 0), Triple(false, "a", 500_000)))
    }

    @Test fun `network change before down stays silent`() {
        val w = BaseWatch(downAfterMs = 180_000)
        val lines = run(w, Triple(true, "a", 0), Triple(false, "a", 10_000), Triple(false, "b", 100_000),
            Triple(false, "b", 400_000), Triple(false, null, 600_000))
        assertEquals(emptyList(), lines)
    }

    @Test fun `test_network_change_after_spoken_resets_silently`() {
        val w = BaseWatch(downAfterMs = 180_000)
        val lines = run(w, Triple(true, "a", 0), Triple(false, "a", 10_000), Triple(false, "a", 190_000),
            Triple(false, "b", 200_000), Triple(true, "b", 210_000), Triple(true, "b", 220_000))
        assertEquals(listOf(190_000L to down), lines)
    }

    @Test fun `via vpn never speaks`() {
        val w = BaseWatch(downAfterMs = 180_000)
        val lines = run(w, Triple(true, "v", 0), Triple(false, "v", 10_000), Triple(false, "v", 400_000),
            Triple(true, "v", 500_000), viaVpn = true)
        assertEquals(emptyList(), lines)
    }

    @Test fun `a flap restarts the clock`() {
        val w = BaseWatch(downAfterMs = 180_000)
        val lines = run(w, Triple(true, "a", 0), Triple(false, "a", 10_000), Triple(true, "a", 100_000),
            Triple(false, "a", 110_000), Triple(false, "a", 289_999), Triple(false, "a", 290_000))
        assertEquals(listOf(290_000L to down), lines)
    }
}
