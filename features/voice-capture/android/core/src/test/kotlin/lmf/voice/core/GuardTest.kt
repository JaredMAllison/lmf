package lmf.voice.core

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull

class GuardTest {
    private val home = Conditions(atHome = true, storageOk = true)
    private val away = Conditions(atHome = false, storageOk = true)
    private val allMics = setOf(MicType.OPEN, MicType.THROAT)
    private val on = Config(passiveEnabled = true, activeEnabled = true, consentedMics = allMics)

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

    @Test fun `passive on a mic type with no consent is refused, for each mic`() {
        // FR-037: the consent set defaults to empty.
        val none = Config(passiveEnabled = true)
        for (mic in listOf(MicType.OPEN, MicType.THROAT)) {
            assertEquals(OffCause.MIC_NOT_CONSENTED, Guard.refusal(Mode.PASSIVE, mic, home, none), "$mic")
        }
        // An undeclared mic is told to declare, not sent to the open-mic switch.
        assertEquals(OffCause.MIC_UNDECLARED, Guard.refusal(Mode.PASSIVE, MicType.UNKNOWN, home, none))
    }

    @Test fun `passive on a consented mic type is allowed, for each mic`() {
        assertNull(Guard.refusal(Mode.PASSIVE, MicType.OPEN, home, on))
        assertNull(Guard.refusal(Mode.PASSIVE, MicType.THROAT, home, on))
        assertNull(Guard.refusal(Mode.PASSIVE, MicType.UNKNOWN, home, on))
    }

    @Test fun `unknown is refused when only the throat mic is consented`() {
        // FR-011: UNKNOWN counts as OPEN, so throat consent does not cover it.
        val throatOnly = on.copy(consentedMics = setOf(MicType.THROAT))
        assertEquals(OffCause.MIC_UNDECLARED, Guard.refusal(Mode.PASSIVE, MicType.UNKNOWN, home, throatOnly))
        assertNull(Guard.refusal(Mode.PASSIVE, MicType.THROAT, home, throatOnly))
    }

    @Test fun `unknown is allowed when the open mic is consented`() {
        val openOnly = on.copy(consentedMics = setOf(MicType.OPEN))
        assertNull(Guard.refusal(Mode.PASSIVE, MicType.UNKNOWN, home, openOnly))
    }

    @Test fun `disabled wins over missing consent`() {
        assertEquals(OffCause.DISABLED, Guard.refusal(Mode.PASSIVE, MicType.THROAT, home, Config()))
    }

    @Test fun `missing consent wins over full storage and over place`() {
        val none = Config(passiveEnabled = true)
        assertEquals(OffCause.MIC_NOT_CONSENTED, Guard.refusal(Mode.PASSIVE, MicType.OPEN, home.copy(storageOk = false), none))
        assertEquals(OffCause.MIC_NOT_CONSENTED, Guard.refusal(Mode.PASSIVE, MicType.OPEN, away, none))
        assertEquals(OffCause.MIC_UNDECLARED, Guard.refusal(Mode.PASSIVE, MicType.UNKNOWN, away, none))
    }

    @Test fun `active is unaffected by the passive consent set`() {
        assertNull(Guard.refusal(Mode.ACTIVE, MicType.THROAT, home, Config(activeEnabled = true)))
    }
}
