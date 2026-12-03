package lmf.voice.core

import kotlin.test.Test
import kotlin.test.assertEquals

/** The per-frame route check (SC-007, FR-018): no frame from another input reaches the file. */
class CaptureInputTest {
    private val pin = 7

    @Test fun `a frame routed to the pinned input is kept`() {
        assertEquals(FrameRoute.ALLOWED, frameRoute(pin, routedId = pin, framesSoFar = 500, routeSeen = true))
    }

    @Test fun `a frame routed to any other input stops capture`() {
        // Unplugging the jack makes Android reroute a live recording to the phone mic silently.
        assertEquals(FrameRoute.OTHER_INPUT, frameRoute(pin, routedId = 3, framesSoFar = 0, routeSeen = false))
        assertEquals(FrameRoute.OTHER_INPUT, frameRoute(pin, routedId = 3, framesSoFar = 500, routeSeen = true))
    }

    @Test fun `no reported route is tolerated during the first frames`() {
        // Some phones report the route a few frames after recording starts.
        for (n in 0 until ROUTE_GRACE_FRAMES) {
            assertEquals(FrameRoute.ALLOWED, frameRoute(pin, routedId = null, framesSoFar = n, routeSeen = false), "frame $n")
        }
    }

    @Test fun `a route never reported after the grace stops capture`() {
        // Fail closed: a phone that never says which mic it is using can't be trusted with it.
        assertEquals(10, ROUTE_GRACE_FRAMES)
        assertEquals(FrameRoute.NEVER_CONFIRMED, frameRoute(pin, routedId = null, framesSoFar = ROUTE_GRACE_FRAMES, routeSeen = false))
        assertEquals(FrameRoute.NEVER_CONFIRMED, frameRoute(pin, routedId = null, framesSoFar = 10_000, routeSeen = false))
    }

    @Test fun `a route that disappears after being seen stops capture, even within the grace`() {
        assertEquals(FrameRoute.ROUTE_LOST, frameRoute(pin, routedId = null, framesSoFar = 2, routeSeen = true))
        assertEquals(FrameRoute.ROUTE_LOST, frameRoute(pin, routedId = null, framesSoFar = 500, routeSeen = true))
    }
}
