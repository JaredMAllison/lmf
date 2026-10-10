package lmf.voice.core

import kotlin.test.Test
import kotlin.test.assertFalse
import kotlin.test.assertTrue

class CaptureInputTest {
    @Test fun `with an external input pinned, the external route is allowed`() {
        assertTrue(routeAllowed(pinnedExternal = true, routed = InputKind.EXTERNAL))
    }

    @Test fun `with an external input pinned, a reroute to the built-in mic stops capture`() {
        // Unplugging the jack makes Android reroute a live recording to the phone mic silently (FR-018).
        assertFalse(routeAllowed(pinnedExternal = true, routed = InputKind.BUILT_IN))
    }

    @Test fun `with an external input pinned, any other route is refused`() {
        assertFalse(routeAllowed(pinnedExternal = true, routed = InputKind.OTHER))
    }

    @Test fun `with the built-in mic pinned, the built-in route is allowed`() {
        assertTrue(routeAllowed(pinnedExternal = false, routed = InputKind.BUILT_IN))
    }

    @Test fun `with the built-in mic pinned, a reroute to an external input stops capture`() {
        // A newly plugged-in mic must be declared before anything is recorded from it (FR-017).
        assertFalse(routeAllowed(pinnedExternal = false, routed = InputKind.EXTERNAL))
    }

    @Test fun `with the built-in mic pinned, any other route is refused`() {
        assertFalse(routeAllowed(pinnedExternal = false, routed = InputKind.OTHER))
    }
}
