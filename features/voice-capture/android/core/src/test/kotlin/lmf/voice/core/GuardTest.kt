package lmf.voice.core

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull

class GuardTest {
    private val home = Conditions(atHome = true, storageOk = true)
    private val away = Conditions(atHome = false, storageOk = true)
    private val on = Config(passiveEnabled = true, activeEnabled = true)

    @Test fun `off is always permitted`() {
        assertNull(Guard.refusal(Mode.OFF, MicType.UNKNOWN, away, Config()))
    }

    @Test fun `disabled by default`() {
        // FR-016: a fresh instance can't record at all.
        assertEquals(OffCause.DISABLED, Guard.refusal(Mode.PASSIVE, MicType.THROAT, home, Config()))
    }

    @Test fun `open mic only at home`() {
        assertNull(Guard.refusal(Mode.PASSIVE, MicType.OPEN, home, on))
        assertEquals(OffCause.AWAY_FROM_HOME, Guard.refusal(Mode.PASSIVE, MicType.OPEN, away, on))
    }

    @Test fun `unknown mic counts as open`() {
        // FR-011, US3 scenario 3.
        assertNull(Guard.refusal(Mode.PASSIVE, MicType.UNKNOWN, home, on))
        assertEquals(OffCause.UNKNOWN_MIC, Guard.refusal(Mode.PASSIVE, MicType.UNKNOWN, away, on))
    }

    @Test fun `throat mic anywhere`() {
        assertNull(Guard.refusal(Mode.PASSIVE, MicType.THROAT, away, on))
    }

    @Test fun `full storage refuses everywhere`() {
        assertEquals(OffCause.STORAGE_FULL, Guard.refusal(Mode.PASSIVE, MicType.THROAT, home.copy(storageOk = false), on))
    }

    @Test fun `active follows the same mic rules and its own switch`() {
        assertEquals(OffCause.DISABLED, Guard.refusal(Mode.ACTIVE, MicType.THROAT, home, Config(passiveEnabled = true)))
        assertEquals(OffCause.AWAY_FROM_HOME, Guard.refusal(Mode.ACTIVE, MicType.OPEN, away, on))
    }
}
