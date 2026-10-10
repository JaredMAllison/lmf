package lmf.voice.core

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

class CaptureInputTest {
    @Test fun `with nothing plugged in there is no input to record from`() {
        // Consent covers the throat mic, not the phone's own mic: refuse rather than fall back.
        assertNull(consentedInput(listOf(InputKind.BUILT_IN, InputKind.BUILT_IN)))
    }

    @Test fun `with no inputs at all there is no input to record from`() {
        assertNull(consentedInput(emptyList()))
    }

    @Test fun `a plugged-in wired headset is chosen over the built-in mics`() {
        assertEquals(2, consentedInput(listOf(InputKind.BUILT_IN, InputKind.OTHER, InputKind.WIRED_HEADSET, InputKind.BUILT_IN)))
    }

    @Test fun `other external inputs are not the throat mic and are refused`() {
        // USB and Bluetooth inputs: no consent covers them yet.
        assertNull(consentedInput(listOf(InputKind.OTHER)))
        assertFalse(mayRecordFrom(InputKind.OTHER))
    }

    @Test fun `audio routed to the built-in mic mid-recording must stop`() {
        // Unplugging the jack makes Android reroute to the phone mic silently.
        assertFalse(mayRecordFrom(InputKind.BUILT_IN))
        assertTrue(mayRecordFrom(InputKind.WIRED_HEADSET))
    }
}
