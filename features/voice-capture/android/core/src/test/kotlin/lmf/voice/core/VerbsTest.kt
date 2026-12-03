package lmf.voice.core

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull

class VerbsTest {
    private fun p(s: String) = VerbParser.parse(s)

    @Test fun `whole-utterance verbs and their synonyms`() {
        assertEquals(Verb.Status, p("status"))
        assertEquals(Verb.Time, p("time"))
        assertEquals(Verb.Time, p("what time is it"))
        assertEquals(Verb.Time, p("what's the time"))
        assertEquals(Verb.Map, p("map"))
        assertEquals(Verb.Task, p("task"))
        assertEquals(Verb.Task, p("next task"))
        assertEquals(Verb.Task, p("what's next"))
        assertEquals(Verb.Elaborate, p("elaborate"))
        assertEquals(Verb.SetMode(Mode.PASSIVE), p("mode passive"))
        assertEquals(Verb.SetMode(Mode.OFF), p("mode off"))
    }

    @Test fun `case and punctuation do not matter for a keyword`() {
        assertEquals(Verb.Status, p("Status."))
        assertEquals(Verb.Time, p("What time is it?"))
        assertEquals(Verb.SetMode(Mode.OFF), p("Mode: off"))
    }

    @Test fun `capture keeps the original text, case and all`() {
        assertEquals(Verb.Capture("ring Skyline about the November date."), p("Capture: ring Skyline about the November date."))
        assertEquals(Verb.Capture("buy milk"), p("capture buy milk"))
        assertEquals(Verb.Capture("buy milk"), p("  Capture, buy milk  "))
        assertEquals(Verb.Capture("buy milk"), p("capture - buy milk"))
        assertEquals(Verb.Capture("buy milk"), p("Capture. buy milk"))
        assertEquals(Verb.Capture("buy milk"), p("capture; buy milk"))
    }

    @Test fun `query carries its text`() {
        assertEquals(Verb.Query("When is the dentist?"), p("Query: When is the dentist?"))
        assertEquals(Verb.Query("dentist"), p("query dentist"))
        assertEquals(Verb.Query("dentist"), p("Query. dentist"))
    }

    @Test fun `leading fillers are dropped`() {
        assertEquals(Verb.Status, p("um, status"))
        assertEquals(Verb.Status, p("Okay hey so status"))
        assertEquals(Verb.Capture("buy milk"), p("uh capture: buy milk"))
    }

    @Test fun `a verb word inside a sentence is not a verb`() {
        assertEquals(Verb.Unmatched("what's the status of the order"), p("what's the status of the order"))
        assertEquals(Verb.Unmatched("I need to capture the moment"), p("I need to capture the moment"))
    }

    @Test fun `mode active is not a command`() {
        assertEquals(Verb.Unmatched("mode active"), p("mode active"))
    }

    @Test fun `a keyword with nothing after it is unmatched`() {
        assertEquals(Verb.Unmatched("capture"), p("capture"))
        assertEquals(Verb.Unmatched("Capture:"), p("Capture:"))
        assertEquals(Verb.Unmatched("query"), p("query"))
    }

    @Test fun `unmatched is exactly the recognizer's text, trimmed`() {
        assertEquals(Verb.Unmatched("Hello there, Gretchen."), p("  Hello there, Gretchen. "))
    }

    @Test fun `blank is unmatched empty`() {
        assertEquals(Verb.Unmatched(""), p(""))
        assertEquals(Verb.Unmatched(""), p("   "))
    }

    // Follow-up for elaborate (O3).

    @Test fun `elaborate targets a map or task reply inside the window`() {
        val f = Followup()
        f.note(Verb.Map, 1_000)
        assertEquals(Verb.Map, f.target(1_000 + Followup.ELABORATE_WINDOW_MS))
        f.note(Verb.Task, 5_000)
        assertEquals(Verb.Task, f.target(6_000))
    }

    @Test fun `elaborate has no target after the window`() {
        val f = Followup()
        f.note(Verb.Map, 0)
        assertNull(f.target(Followup.ELABORATE_WINDOW_MS + 1))
    }

    @Test fun `any other verb clears the follow-up`() {
        val f = Followup()
        f.note(Verb.Task, 0)
        f.note(Verb.Status, 10)
        assertNull(f.target(20))
        f.note(Verb.Map, 30)
        f.note(Verb.Elaborate, 40)
        assertNull(f.target(50))
    }

    @Test fun `nothing noted means no target`() {
        assertNull(Followup().target(0))
    }

    @Test fun `curly apostrophes from the recognizer are dropped like straight ones`() {
        assertEquals(Verb.Task, VerbParser.parse("What\u2019s next"))
        assertEquals(Verb.Time, VerbParser.parse("what\u2018s the time"))
    }
}
