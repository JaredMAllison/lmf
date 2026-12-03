package lmf.voice.core

import kotlin.test.Test
import kotlin.test.assertEquals

class ModeDisplayTest {
    @Test fun `off shows the reason and the place`() {
        val s = ModeMachine.boot(0)
        assertEquals("Voice: Off", ModeDisplay.title(s))
        assertEquals("Off after restart. Set a mode to start recording. (Away)", ModeDisplay.detail(s, atHome = false))
    }

    @Test fun `recording names the mic`() {
        val s = ModeMachine.boot(0).copy(mode = Mode.PASSIVE, cause = null, mic = MicType.THROAT)
        assertEquals("Voice: Passive, throat mic", ModeDisplay.title(s))
        assertEquals("Recording. Home.", ModeDisplay.detail(s, atHome = true))
    }
}
