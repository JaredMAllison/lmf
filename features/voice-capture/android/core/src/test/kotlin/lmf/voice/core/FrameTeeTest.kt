package lmf.voice.core

import kotlin.test.Test
import kotlin.test.assertContentEquals
import kotlin.test.assertEquals
import kotlin.test.assertNull

class FrameTeeTest {
    private fun frame(n: Int) = ShortArray(4) { n.toShort() }

    @Test fun `the writer gets every frame in order even when a subscriber never reads`() {
        // FR-021: the recognizer stalls, the file keeps everything.
        val written = mutableListOf<Short>()
        val tee = FrameTee { written += it[0] }
        val stalled = tee.subscribe(capacity = 2)
        repeat(100) { tee.push(frame(it)) }
        assertEquals((0 until 100).map { it.toShort() }, written)
        assertEquals(98, stalled.dropped)
    }

    @Test fun `a subscriber keeps the oldest frames it had room for`() {
        val tee = FrameTee { }
        val sub = tee.subscribe(capacity = 2)
        repeat(5) { tee.push(frame(it)) }
        assertEquals(0, sub.poll()!![0].toInt())
        assertEquals(1, sub.poll()!![0].toInt())
        assertNull(sub.poll())
    }

    @Test fun `subscribers get a copy the writer cannot disturb`() {
        val tee = FrameTee { it.fill(-1) } // a writer that scribbles on its buffer
        val sub = tee.subscribe(capacity = 4)
        tee.push(frame(7))
        assertContentEquals(frame(7), sub.poll())
    }

    @Test fun `close empties subscribers so nothing shows after off`() {
        // SC-009, US5 scenario 2.
        val tee = FrameTee { }
        val sub = tee.subscribe(capacity = 8)
        repeat(3) { tee.push(frame(it)) }
        tee.close()
        assertNull(sub.poll())
    }

    @Test fun `a frame that races close is dropped, not thrown`() {
        // Review finding: Off closes the tee from another thread while the capture loop still
        // holds one more frame. Throwing there would kill the capture service.
        var written = 0
        val tee = FrameTee { written++ }
        val sub = tee.subscribe(capacity = 8)
        tee.close()
        tee.push(frame(9))
        assertEquals(0, written)
        assertNull(sub.poll())
    }

    @Test fun `unsubscribing stops delivery`() {
        val tee = FrameTee { }
        val sub = tee.subscribe(capacity = 8)
        tee.unsubscribe(sub)
        tee.push(frame(1))
        assertNull(sub.poll())
    }

    @Test fun `a subscriber added after close never receives anything`() {
        // Review focus: the privacy screen opens just as Off lands.
        val tee = FrameTee { }
        tee.close()
        val late = tee.subscribe(capacity = 4)
        assertNull(late.poll())
    }
}
