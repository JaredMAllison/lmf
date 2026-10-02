package lmf.voice.core

import java.time.LocalTime
import java.time.ZoneId
import java.time.ZonedDateTime
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

class DayMapTest {
    private val zone = ZoneId.of("America/Los_Angeles")
    private val now = ZonedDateTime.of(2026, 10, 1, 19, 40, 0, 0, zone)
    private val passive = ModeMachine.boot(0).copy(mode = Mode.PASSIVE, cause = null, mic = MicType.THROAT)

    // --- the live line: the phone's own first sentence ---

    @Test fun `live line says the mode and the place`() {
        assertEquals("Mode is Passive, home.", LiveLine.text(LiveStatus(passive, atHome = true, waiting = 0, keptAside = 0)))
    }

    @Test fun `backlog and kept-aside are said only when there are some`() {
        assertEquals("Mode is Passive, away. 3 segments waiting to sync. 1 segment kept aside.",
            LiveLine.text(LiveStatus(passive, atHome = false, waiting = 3, keptAside = 1)))
        assertEquals("Mode is Passive, home. 1 segment waiting to sync.",
            LiveLine.text(LiveStatus(passive, atHome = true, waiting = 1, keptAside = 0)))
    }

    @Test fun `several kept-aside segments are counted in the plural`() {
        // Operator, 2026-10-01: "Mode is _. _ [segments] kept aside."
        assertEquals("Mode is Off, home. 2 segments kept aside.",
            LiveLine.text(LiveStatus(ModeMachine.boot(0), atHome = true, waiting = 0, keptAside = 2)))
    }

    @Test fun `an agent that isn't running is said, not hidden`() {
        assertEquals("Voice capture isn't running.", LiveLine.text(LiveStatus(null, atHome = false, waiting = 0, keptAside = 0)))
    }

    @Test fun `status adds the declared mic`() {
        assertEquals("Mode is Passive, home. Throat mic.", LiveLine.status(LiveStatus(passive, atHome = true, waiting = 0, keptAside = 0)))
        assertEquals("Voice capture isn't running.", LiveLine.status(LiveStatus(null, atHome = true, waiting = 0, keptAside = 0)))
    }

    // --- the cached map, always spoken with its age ---

    @Test fun `a map from today names the time and the part of the day`() {
        assertEquals("From 7:40 this morning: Systems fine.", MapPhrasing.aged("Systems fine.", "2026-10-01T07:40:00-07:00", now, clock24 = false))
        assertEquals("From 2:05 this afternoon: X", MapPhrasing.aged("X", "2026-10-01T14:05:00-07:00", now, clock24 = false))
        assertEquals("From 18:20 this evening: X", MapPhrasing.aged("X", "2026-10-01T18:20:00-07:00", now, clock24 = true))
    }

    @Test fun `a map from yesterday says yesterday`() {
        assertEquals("From yesterday at 6:20 PM: X", MapPhrasing.aged("X", "2026-09-30T18:20:00-07:00", now, clock24 = false))
        assertEquals("From yesterday at 18:20: X", MapPhrasing.aged("X", "2026-09-30T18:20:00-07:00", now, clock24 = true))
    }

    @Test fun `an older map says how many days old`() {
        assertEquals("This map is 9 days old: X", MapPhrasing.aged("X", "2026-09-22T08:00:00-07:00", now, clock24 = false))
    }

    @Test fun `the age is read in the phone's zone, not the host's`() {
        // 02:40 UTC on the 2nd is 19:40 on the 1st in Los Angeles: today, this evening.
        assertEquals("From 7:40 this evening: X", MapPhrasing.aged("X", "2026-10-02T02:40:00Z", now, clock24 = false))
    }

    @Test fun `a host clock slightly ahead reads as today, not as a negative age`() {
        assertEquals("From 7:45 this evening: X", MapPhrasing.aged("X", "2026-10-01T19:45:00-07:00", now, clock24 = false))
    }

    @Test fun `an unreadable time is said, never guessed`() {
        assertEquals("From an unknown time: X", MapPhrasing.aged("X", "soon", now, clock24 = false))
    }

    // --- fresh, cached, or nothing ---

    private val fresh = MapText("Fresh.", "2026-10-01T19:39:00-07:00")
    private val cached = MapText("Old.", "2026-10-01T07:40:00-07:00")

    @Test fun `a fresh map is spoken as is`() {
        assertEquals("Fresh.", MapSpeech.words(Fetch.OK, fresh, cached, now, clock24 = false, verbose = false))
    }

    @Test fun `no answer speaks the cache age first`() {
        assertEquals("From 7:40 this morning: Old.", MapSpeech.words(Fetch.UNREACHABLE, null, cached, now, clock24 = false, verbose = false))
    }

    @Test fun `a refused login is said before the cache`() {
        assertEquals("The cockpit refused the login. From 7:40 this morning: Old.",
            MapSpeech.words(Fetch.REFUSED, null, cached, now, clock24 = false, verbose = false))
    }

    @Test fun `with no cache it says so`() {
        assertEquals("No map yet; the host hasn't answered since the app started.",
            MapSpeech.words(Fetch.UNREACHABLE, null, null, now, clock24 = false, verbose = false))
        assertEquals("No longer version cached.", MapSpeech.words(Fetch.UNREACHABLE, null, null, now, clock24 = false, verbose = true))
    }

    // --- the hold slot ---

    @Test fun `the slot resolves to a known command`() {
        assertEquals("time", Quickhacks.resolve("time"))
        assertEquals("status", Quickhacks.resolve(" Status "))
    }

    @Test fun `an unknown or empty slot falls back to map`() {
        assertEquals("map", Quickhacks.resolve("weather"))
        assertEquals("map", Quickhacks.resolve(""))
        assertEquals("map", Quickhacks.resolve(null))
    }

    // --- time ---

    @Test fun `time follows the phone's clock setting`() {
        assertEquals("It's 7:42 AM.", TimePhrasing.say(LocalTime.of(7, 42), clock24 = false))
        assertEquals("It's 7:42 PM.", TimePhrasing.say(LocalTime.of(19, 42), clock24 = false))
        assertEquals("It's 19:42.", TimePhrasing.say(LocalTime.of(19, 42), clock24 = true))
    }

    // --- "elaborate" ---

    @Test fun `elaborate is heard through fillers, case and punctuation`() {
        assertTrue(ElaborateMatcher.matches(listOf("Elaborate.")))
        assertTrue(ElaborateMatcher.matches(listOf("uh elaborate")))
        assertTrue(ElaborateMatcher.matches(listOf("collaborate", "elaborate")))  // any of the recogniser's guesses
    }

    @Test fun `anything else is not elaborate`() {
        assertFalse(ElaborateMatcher.matches(listOf("don't elaborate")))
        assertFalse(ElaborateMatcher.matches(listOf("collaborate")))
        assertFalse(ElaborateMatcher.matches(emptyList()))
    }

    // --- whether the "elaborate" window may open (final review: it must never take the mic from capture) ---

    @Test fun `the window never opens while capture is recording`() {
        assertFalse(ElaborateGate.mayListen(Mode.PASSIVE, micGranted = true, recognizerAvailable = true))
        assertFalse(ElaborateGate.mayListen(Mode.ACTIVE, micGranted = true, recognizerAvailable = true))
    }

    @Test fun `the window opens when capture is off or not running, with a mic and a recogniser`() {
        assertTrue(ElaborateGate.mayListen(Mode.OFF, micGranted = true, recognizerAvailable = true))
        assertTrue(ElaborateGate.mayListen(null, micGranted = true, recognizerAvailable = true))
        assertFalse(ElaborateGate.mayListen(null, micGranted = false, recognizerAvailable = true))
        assertFalse(ElaborateGate.mayListen(null, micGranted = true, recognizerAvailable = false))
    }

    @Test fun `no cockpit address is said as a missing setting, not as a host that didn't answer`() {
        // Device test 2026-10-01: an empty URL was spoken as "the host hasn't answered".
        assertEquals("No cockpit address is set. From 7:40 this morning: Old.",
            MapSpeech.words(Fetch.UNCONFIGURED, null, cached, now, clock24 = false, verbose = false))
        assertEquals("No cockpit address is set; add it in Voice capture's settings.",
            MapSpeech.words(Fetch.UNCONFIGURED, null, null, now, clock24 = false, verbose = false))
    }

    // --- the stamp leads (operator, 2026-10-01: "I would want the timestamp at the very beginning") ---

    private val live = "Mode is Off, home. 2 segments kept aside."

    @Test fun `a cached brief leads with its stamp, then the live line, then the old map`() {
        assertEquals("From 7:40 this morning. Mode is Off, home. 2 segments kept aside. Old.",
            MapSpeech.words(Fetch.UNREACHABLE, null, cached, now, clock24 = false, verbose = false, live = live))
    }

    @Test fun `a reason for the cache follows the stamp`() {
        assertEquals("From 7:40 this morning. The cockpit refused the login. Mode is Off, home. 2 segments kept aside. Old.",
            MapSpeech.words(Fetch.REFUSED, null, cached, now, clock24 = false, verbose = false, live = live))
    }

    @Test fun `a fresh brief is the live line then the map`() {
        assertEquals("Mode is Off, home. 2 segments kept aside. Fresh.",
            MapSpeech.words(Fetch.OK, fresh, cached, now, clock24 = false, verbose = false, live = live))
    }

    @Test fun `with no cache the live line still comes first`() {
        assertEquals("Mode is Off, home. 2 segments kept aside. No map yet; the host hasn't answered since the app started.",
            MapSpeech.words(Fetch.UNREACHABLE, null, null, now, clock24 = false, verbose = false, live = live))
    }

    // --- pauses between items (operator, 2026-10-01: "lets add pauses between items throughout") ---

    @Test fun `sentences are separate items`() {
        assertEquals(listOf("Nothing due today.", "51 tasks overdue.", "Next up: Home blood-pressure check (log on kp.org).", "Systems fine."),
            SpeechChunks.split("Nothing due today. 51 tasks overdue. Next up: Home blood-pressure check (log on kp.org). Systems fine."))
    }

    @Test fun `list entries are separate items`() {
        assertEquals(listOf("Overdue: 51.", "Most recently due: 1: A (due 2026-09-30)", "2: B (due 2026-09-21)", "and 49 more."),
            SpeechChunks.split("Overdue: 51. Most recently due: 1: A (due 2026-09-30); 2: B (due 2026-09-21); and 49 more."))
    }

    @Test fun `nothing to say gives nothing to speak`() {
        assertEquals(emptyList(), SpeechChunks.split("  "))
    }
}
