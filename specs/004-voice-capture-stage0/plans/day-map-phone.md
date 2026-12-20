# Voice Capture: Day Map, Phone Side — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The side-button hold (or a tile) runs a chosen spoken command; `map` speaks the phone's live line and the cockpit's day map. A cached map is spoken age first. Any press stops speech. After a brief, "elaborate" gets the verbose map.

**Architecture:** Everything that decides *what to say* goes in the pure core (`DayMap.kt`, unit-tested): the live line, age phrasing, fresh-or-cached, slot resolution, time, matching "elaborate". The app adds Android glue only:
- `MapClient` and `MapCache` (the network and its cache);
- `Speaker` (text-to-speech with barge-in);
- `ElaborateWindow` (on-device recognition);
- one invisible `AssistActivity` that both triggers open.

Android only lets a foreground app use the mic, so that activity stays open until the answer and the listening window are over. A second press reaches the same activity and stops it.

**Tech Stack:** Kotlin 2.4.0 / AGP 9.4.1, minSdk 31; Android `TextToSpeech`, `SpeechRecognizer.createOnDeviceSpeechRecognizer` (API 31), `org.json`, `HttpURLConnection`. No new dependencies.

**Spec:** `specs/004-voice-capture-stage0/2026-10-01-day-map-phone-design.md` (approved 2026-10-01). Host side: cockpit `/api/map`, live in production.

**Built before writing:**
- Core: 83 tests pass, 19 of them new.
- The debug APK builds (2.9 MB); lint shows 0 errors and 11 warnings, against 10 before. The new one is the same plain-text `setText` style as the others: the settings screen is built in code, by design.
- Self-review fixed one defect before writing. The spoken backlog counts were cached at each mode change, so they went stale as sync drained. They are now read from disk at the moment of speaking.
- **Nothing here has run on a phone.** Task 6 is the A16 checklist.

## Global Constraints

- Consent: *"I got approval to work on it tonight, and for the throatmic to be always passive at home."* Enforcement is Android's mic permission; **no in-app consent mechanism** (*"No need to over-engineer."*).
- Speaking needs no microphone. Only the "elaborate" window listens, and only with `RECORD_AUDIO` granted and **on-device** recognition available; otherwise it is silently brief only.
- A cached map is always spoken **with its age first** and never refused for being old.
- Barge-in: a trigger press while speaking stops speech and runs nothing. FR-032 is amended so that audio focus is released on completion **or interruption**.
- The hold slot holds one of `map`, `status`, `time`; anything else runs `map`, and Settings says so.
- Credentials are written to the phone by `adb run-as` or typed in Settings. They are never put in chat, logs or speech, and never follow a redirect.
- Out of scope: background refresh, the full Quickhack vocabulary, `task` in the slot.
- Build and test (home-directory toolchain, `wearable-adr-009`):
  `JAVA_HOME=$HOME/.local/opt/jdk-17.0.20.1+1 ANDROID_HOME=$HOME/Android/sdk $HOME/.local/opt/gradle-9.7.1/bin/gradle -p features/voice-capture/android --console=plain <tasks>`
  In every Run line below, `…` stands for everything before `<tasks>`; run from the repository root.
- **Remediation on contact** (operator, 2026-10-01): every simplify, generalize or blast-radius opportunity found while building is either fixed now (small, in code this build touches, tested) or becomes a follow-up task. Each is ledgered.

## Review Focus

Most likely to bite first:

1. **Passive is recording when the "elaborate" window opens.** Two captures may compete for the mic. Expected: the window closes silently and Passive is unaffected. → Task 6, step 7.
2. **A press while the window is listening.** Expected: the window closes and nothing runs. → Task 4, `onNewIntent` cancels the window; Task 6, step 3b.
3. **The host's clock runs slightly ahead of the phone's.** Expected: the cached map reads as "this evening", never as a negative age. → Task 1, `a host clock slightly ahead reads as today`.
4. **An unknown name typed into the slot.** Expected: the hold runs `map`, and Settings says *"Hold runs: map."* → Task 1, `an unknown or empty slot falls back to map`; Task 6, step 6.
5. **Text-to-speech isn't ready within 2 s** (engine missing or still loading). Expected: the words appear as a notification and the flow carries on. → Task 3, `Speaker.started(false)`; it can only be exercised on a device with no engine.

## File structure

| File | Responsibility |
|---|---|
| `core/.../DayMap.kt` (new) | `LiveStatus`, `LiveLine`, `MapText`, `Fetch`, `MapPhrasing`, `MapSpeech`, `Quickhacks`, `TimePhrasing`, `ElaborateMatcher`. Pure. |
| `core/.../ModeDisplay.kt` (modify) | `micName` becomes public so `LiveLine.status` reuses it. |
| `app/.../MapClient.kt` (new) | GET `/api/map` with basic auth; no redirects; `Fetch` outcome. |
| `app/.../MapCache.kt` (new) | Last good brief and verbose, with `generated_at`. |
| `app/.../Speaker.kt` (new) | Text-to-speech queue, barge-in `stop()`, audio focus, notification fallback. |
| `app/.../ElaborateWindow.kt` (new) | A 4 s on-device listening window for "elaborate". |
| `app/.../AssistActivity.kt` (new) | Runs the slot's Quickhack; holds the foreground during the whole interaction. |
| `app/.../SlotTileService.kt` (new) | The fallback trigger. |
| `app/.../Prefs.kt`, `SettingsActivity.kt` (modify) | Cockpit URL, user and password; the hold slot. |
| `app/.../CaptureService.kt`, `SegmentSync.kt` (modify) | `CaptureService.live(context)`: mode and place from the agent, counts read from disk. |
| `app/src/main/AndroidManifest.xml` (modify) | `AssistActivity` with `ACTION_ASSIST`; `SlotTileService`. |

Paths are relative to `features/voice-capture/android/`; `core/...` is `core/src/main/kotlin/lmf/voice/core/`, `app/...` is `app/src/main/kotlin/lmf/voice/app/`.

---

### Task 1: The core — what to say

**Files:**
- Create: `core/src/main/kotlin/lmf/voice/core/DayMap.kt`
- Modify: `core/src/main/kotlin/lmf/voice/core/ModeDisplay.kt` (`micName` public)
- Test: `core/src/test/kotlin/lmf/voice/core/DayMapTest.kt`

**Interfaces:**
- Consumes: `ModeState`, `Mode`, `MicType`, `ModeMachine.boot` (existing core).
- Produces:
  - `data class LiveStatus(val state: ModeState?, val atHome: Boolean, val waiting: Int, val keptAside: Int)`;
  - `LiveLine.text(LiveStatus): String`, `LiveLine.status(LiveStatus): String`;
  - `data class MapText(val text: String, val generatedAt: String)`;
  - `enum class Fetch { OK, UNREACHABLE, REFUSED }`;
  - `MapPhrasing.none()` and `MapPhrasing.aged(text, generatedAt, now: ZonedDateTime, clock24): String`;
  - `MapSpeech.words(fetch, fresh: MapText?, cached: MapText?, now, clock24, verbose): String`;
  - `Quickhacks.DEFAULT`, `Quickhacks.names`, `Quickhacks.resolve(String?): String`;
  - `TimePhrasing.say(LocalTime, clock24): String`;
  - `ElaborateMatcher.matches(List<String>): Boolean`;
  - `ModeDisplay.micName(MicType): String`.

- [ ] **Step 1: Write the failing tests**

`core/src/test/kotlin/lmf/voice/core/DayMapTest.kt`:

```kotlin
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
        assertEquals("Passive, home.", LiveLine.text(LiveStatus(passive, atHome = true, waiting = 0, keptAside = 0)))
    }

    @Test fun `backlog and kept-aside are said only when there are some`() {
        assertEquals("Passive, away. 3 segments waiting to sync. 1 kept aside.",
            LiveLine.text(LiveStatus(passive, atHome = false, waiting = 3, keptAside = 1)))
        assertEquals("Passive, home. 1 segment waiting to sync.",
            LiveLine.text(LiveStatus(passive, atHome = true, waiting = 1, keptAside = 0)))
    }

    @Test fun `an agent that isn't running is said, not hidden`() {
        assertEquals("Voice capture isn't running.", LiveLine.text(LiveStatus(null, atHome = false, waiting = 0, keptAside = 0)))
    }

    @Test fun `status adds the declared mic`() {
        assertEquals("Passive, home. Throat mic.", LiveLine.status(LiveStatus(passive, atHome = true, waiting = 0, keptAside = 0)))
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
}
```

What they pin:
- every exact sentence, so a wording change is deliberate;
- the age rules (today with the part of the day, yesterday with the time, otherwise "N days old"), always read in the **phone's** zone;
- fresh beats cached; a refused login is said before the cache;
- the slot fallback;
- the clock setting;
- "elaborate" heard through fillers but not inside "don't elaborate".

- [ ] **Step 2: Run, and confirm they fail**

Run: `… :core:test --tests 'lmf.voice.core.DayMapTest'`
Expected: compilation fails with `Unresolved reference 'LiveLine'` (and the other new names).

- [ ] **Step 3: Make `micName` public**

In `core/src/main/kotlin/lmf/voice/core/ModeDisplay.kt`, change `    private fun micName(m: MicType) = when (m) {` to `    fun micName(m: MicType) = when (m) {`.

- [ ] **Step 4: Write the core**

`core/src/main/kotlin/lmf/voice/core/DayMap.kt`:

```kotlin
package lmf.voice.core

import java.time.LocalTime
import java.time.OffsetDateTime
import java.time.ZonedDateTime
import java.time.format.DateTimeFormatter
import java.time.format.DateTimeParseException
import java.time.temporal.ChronoUnit
import java.util.Locale

/*
 * The day map, phone side (specs/004-voice-capture-stage0/2026-10-01-day-map-phone-design.md).
 * Everything here decides what to SAY; nothing here touches Android. The app layer fetches,
 * caches, speaks and listens.
 */

/** What the phone knows about itself. `state` is null when the capture agent isn't running. */
data class LiveStatus(val state: ModeState?, val atHome: Boolean, val waiting: Int, val keptAside: Int)

/** The phone's own first sentence, always live, never cached. */
object LiveLine {
    fun text(s: LiveStatus): String {
        val st = s.state ?: return "Voice capture isn't running."
        val mode = st.mode.name.lowercase().replaceFirstChar { it.uppercase() }
        val parts = mutableListOf("$mode, ${if (s.atHome) "home" else "away"}.")
        if (s.waiting > 0) parts += "${s.waiting} ${if (s.waiting == 1) "segment" else "segments"} waiting to sync."
        if (s.keptAside > 0) parts += "${s.keptAside} kept aside."
        return parts.joinToString(" ")
    }

    /** The `status` Quickhack: the live line plus the declared mic. */
    fun status(s: LiveStatus): String {
        val st = s.state ?: return text(s)
        return "${text(s)} ${ModeDisplay.micName(st.mic).replaceFirstChar { it.uppercase() }}."
    }
}

/** A map as the cockpit served it: its text and when the cockpit built it (ISO-8601 with offset). */
data class MapText(val text: String, val generatedAt: String)

/** How the fetch went. REFUSED = the cockpit answered 401: the login is wrong. */
enum class Fetch { OK, UNREACHABLE, REFUSED }

/** A cached map is always spoken with its age first, and never refused for being old. */
object MapPhrasing {
    fun none() = "No map yet; the host hasn't answered since the app started."

    fun aged(text: String, generatedAt: String, now: ZonedDateTime, clock24: Boolean): String {
        val at = try {
            OffsetDateTime.parse(generatedAt).atZoneSameInstant(now.zone)
        } catch (e: DateTimeParseException) {
            return "From an unknown time: $text"
        }
        val days = ChronoUnit.DAYS.between(at.toLocalDate(), now.toLocalDate())
        return when {
            days <= 0 -> "From ${clock(at.toLocalTime(), clock24, withPeriod = false)} ${partOfDay(at.hour)}: $text"
            days == 1L -> "From yesterday at ${clock(at.toLocalTime(), clock24, withPeriod = true)}: $text"
            else -> "This map is $days days old: $text"
        }
    }

    private fun partOfDay(hour: Int) = when {
        hour < 12 -> "this morning"
        hour < 17 -> "this afternoon"
        else -> "this evening"
    }
}

/** Fresh, cached, or nothing: the words `map` speaks after the live line. */
object MapSpeech {
    fun words(fetch: Fetch, fresh: MapText?, cached: MapText?, now: ZonedDateTime, clock24: Boolean, verbose: Boolean): String {
        if (fetch == Fetch.OK && fresh != null) return fresh.text
        val prefix = if (fetch == Fetch.REFUSED) "The cockpit refused the login. " else ""
        val body = when {
            cached != null -> MapPhrasing.aged(cached.text, cached.generatedAt, now, clock24)
            verbose -> "No longer version cached."
            else -> MapPhrasing.none()
        }
        return prefix + body
    }
}

/** The commands the side-button hold can run. Only those that need no microphone, for now. */
object Quickhacks {
    const val DEFAULT = "map"
    val names = listOf("map", "status", "time")

    /** An unknown or empty slot runs `map`, so the hold always says something. */
    fun resolve(slot: String?): String = slot?.trim()?.lowercase()?.takeIf { it in names } ?: DEFAULT
}

object TimePhrasing {
    fun say(t: LocalTime, clock24: Boolean) = "It's ${clock(t, clock24, withPeriod = true)}."
}

/** Whether the recogniser heard "elaborate". It returns several guesses; any one is enough. */
object ElaborateMatcher {
    private val fillers = setOf("uh", "um", "er", "ah", "okay", "ok", "please")

    fun matches(heard: List<String>): Boolean = heard.any { guess ->
        guess.lowercase().replace(Regex("[^a-z' ]"), " ").split(' ')
            .filter { it.isNotBlank() && it !in fillers } == listOf("elaborate")
    }
}

/** "7:42", "7:42 PM" or "19:42". With the period omitted when the sentence already says it. */
internal fun clock(t: LocalTime, clock24: Boolean, withPeriod: Boolean): String = when {
    clock24 -> t.format(DateTimeFormatter.ofPattern("H:mm"))
    withPeriod -> t.format(DateTimeFormatter.ofPattern("h:mm a", Locale.US))
    else -> t.format(DateTimeFormatter.ofPattern("h:mm"))
}
```

- [ ] **Step 5: Run the whole core suite**

Run: `… :core:test --rerun`
Expected: `BUILD SUCCESSFUL`; `DayMapTest` 19 tests, 0 failures; 83 core tests in total.

- [ ] **Step 6: Commit**

```bash
git add features/voice-capture/android/core
git commit -m "feat(voice-capture): day map core — live line, aged cache, slot, time, elaborate matcher"
```

---

### Task 2: Fetching and caching the map

**Files:**
- Create: `app/src/main/kotlin/lmf/voice/app/MapClient.kt`, `app/src/main/kotlin/lmf/voice/app/MapCache.kt`
- Modify: `app/src/main/kotlin/lmf/voice/app/Prefs.kt`

**Interfaces:**
- Consumes: `Fetch`, `MapText` (Task 1).
- Produces:
  - `Prefs.cockpitUrl`, `Prefs.cockpitUser`, `Prefs.cockpitPassword`, `Prefs.holdSlot` (default `"map"`);
  - `MapClient(prefs).get(verbose: Boolean): MapClient.Result(fetch: Fetch, map: MapText?)`, blocking;
  - `MapCache(context).save(verbose, MapText)` and `MapCache(context).load(verbose): MapText?`.

Android glue: no JVM unit tests (it needs a device). The deciding logic is in Task 1. The gate here is the build and lint; behaviour is checked in Task 6.

- [ ] **Step 1: Add the settings to `Prefs.kt`**

```diff
--- a/features/voice-capture/android/app/src/main/kotlin/lmf/voice/app/Prefs.kt
+++ b/features/voice-capture/android/app/src/main/kotlin/lmf/voice/app/Prefs.kt
@@ -19,5 +19,23 @@
         get() = p.getBoolean("passive_enabled", false)
         set(v) = p.edit().putBoolean("passive_enabled", v).apply()
 
+    /** The cockpit serving the day map, e.g. http://192.0.2.8:9100, and its basic-auth login. */
+    var cockpitUrl: String
+        get() = p.getString("cockpit_url", "") ?: ""
+        set(v) = p.edit().putString("cockpit_url", v.trim().trimEnd('/')).apply()
+
+    var cockpitUser: String
+        get() = p.getString("cockpit_user", "") ?: ""
+        set(v) = p.edit().putString("cockpit_user", v.trim()).apply()
+
+    var cockpitPassword: String
+        get() = p.getString("cockpit_password", "") ?: ""
+        set(v) = p.edit().putString("cockpit_password", v).apply()
+
+    /** Which Quickhack the side-button hold runs (see core Quickhacks). */
+    var holdSlot: String
+        get() = p.getString("hold_slot", "map") ?: "map"
+        set(v) = p.edit().putString("hold_slot", v.trim().lowercase()).apply()
+
     fun config() = Config(passiveEnabled = passiveEnabled, activeEnabled = false)
 }
```

- [ ] **Step 2: Write `MapClient.kt`**

```kotlin
package lmf.voice.app

import android.util.Base64
import lmf.voice.core.Fetch
import lmf.voice.core.MapText
import org.json.JSONException
import org.json.JSONObject
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL

/** Fetches the day map from the cockpit's /api/map. Blocking; call from a worker thread. */
class MapClient(private val prefs: Prefs) {
    data class Result(val fetch: Fetch, val map: MapText?)

    fun get(verbose: Boolean): Result {
        val base = prefs.cockpitUrl.ifEmpty { return Result(Fetch.UNREACHABLE, null) }
        val conn = try {
            URL("$base/api/map?detail=${if (verbose) "verbose" else "brief"}").openConnection() as HttpURLConnection
        } catch (e: IOException) {
            return Result(Fetch.UNREACHABLE, null)
        }
        return try {
            conn.connectTimeout = 5_000
            conn.readTimeout = 5_000
            // The login travels only to the configured cockpit, never to wherever it redirects.
            conn.instanceFollowRedirects = false
            if (prefs.cockpitUser.isNotEmpty()) {
                val pair = "${prefs.cockpitUser}:${prefs.cockpitPassword}".toByteArray()
                conn.setRequestProperty("Authorization", "Basic " + Base64.encodeToString(pair, Base64.NO_WRAP))
            }
            when (conn.responseCode) {
                200 -> {
                    val o = JSONObject(conn.inputStream.bufferedReader().readText())
                    Result(Fetch.OK, MapText(o.getString("text"), o.getString("generated_at")))
                }
                401 -> Result(Fetch.REFUSED, null)
                else -> Result(Fetch.UNREACHABLE, null)
            }
        } catch (e: IOException) {
            Result(Fetch.UNREACHABLE, null)
        } catch (e: JSONException) {
            Result(Fetch.UNREACHABLE, null)
        } finally {
            conn.disconnect()
        }
    }
}
```

Security:
- `instanceFollowRedirects = false` keeps the login from being sent to wherever a redirect points.
- The login travels as HTTP basic auth over plain HTTP. That is the same posture as the base token: on the home network it is plaintext on Wi-Fi, and away from home WireGuard encrypts it.
- Nothing is logged.

- [ ] **Step 3: Write `MapCache.kt`**

```kotlin
package lmf.voice.app

import android.content.Context
import lmf.voice.core.MapText

/** The last good brief and verbose map, each with the time the cockpit built it. App-private. */
class MapCache(context: Context) {
    private val p = context.getSharedPreferences("daymap", Context.MODE_PRIVATE)

    fun save(verbose: Boolean, map: MapText) {
        val k = key(verbose)
        p.edit().putString("${k}_text", map.text).putString("${k}_at", map.generatedAt).apply()
    }

    fun load(verbose: Boolean): MapText? {
        val k = key(verbose)
        val text = p.getString("${k}_text", null) ?: return null
        return MapText(text, p.getString("${k}_at", null) ?: "")
    }

    private fun key(verbose: Boolean) = if (verbose) "verbose" else "brief"
}
```

- [ ] **Step 4: Build and lint**

Run: `… :app:lintDebug :app:assembleDebug`
Expected: `BUILD SUCCESSFUL`, lint `0 errors`.

- [ ] **Step 5: Commit**

```bash
git add features/voice-capture/android/app/src/main/kotlin/lmf/voice/app/{Prefs,MapClient,MapCache}.kt
git commit -m "feat(voice-capture): fetch the day map from the cockpit (basic auth, no redirects) and cache it"
```

---

### Task 3: Speaking and listening

**Files:**
- Create: `app/src/main/kotlin/lmf/voice/app/Speaker.kt`, `app/src/main/kotlin/lmf/voice/app/ElaborateWindow.kt`

**Interfaces:**
- Consumes: `ElaborateMatcher` (Task 1).
- Produces:
  - `Speaker(context)`: `say(text, onDone: (() -> Unit)? = null)`, `stop()`, `shutdown()`. Main thread only.
  - `ElaborateWindow(context)`: `listen(onElaborate: () -> Unit, onClosed: () -> Unit)` and `cancel()`. Main thread only.

- [ ] **Step 1: Write `Speaker.kt`**

```kotlin
package lmf.voice.app

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.content.Context
import android.media.AudioAttributes
import android.media.AudioFocusRequest
import android.media.AudioManager
import android.os.Handler
import android.os.Looper
import android.speech.tts.TextToSpeech
import android.speech.tts.UtteranceProgressListener

/**
 * On-device text-to-speech that any press can stop at once (barge-in). Holds audio focus while
 * speaking and releases it on completion or interruption (FR-032 as amended). Main thread only.
 */
class Speaker(context: Context) {
    private val app = context.applicationContext
    private val main = Handler(Looper.getMainLooper())
    private val audio = app.getSystemService(AudioManager::class.java)
    private val attrs = AudioAttributes.Builder()
        .setUsage(AudioAttributes.USAGE_ASSISTANT)
        .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
        .build()
    private val focus = AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN_TRANSIENT_MAY_DUCK).setAudioAttributes(attrs).build()
    private var ready: Boolean? = null // null = still starting
    private val waiting = mutableListOf<Pair<String, (() -> Unit)?>>()
    private val callbacks = mutableMapOf<String, (() -> Unit)?>()
    private var next = 0
    private val tts = TextToSpeech(app) { status -> main.post { started(status == TextToSpeech.SUCCESS) } }

    init {
        tts.setAudioAttributes(attrs)
        tts.setOnUtteranceProgressListener(object : UtteranceProgressListener() {
            override fun onStart(id: String) {}
            override fun onDone(id: String) { main.post { finished(id) } }
            @Deprecated("Deprecated in Java") override fun onError(id: String) { main.post { finished(id) } }
            override fun onStop(id: String, interrupted: Boolean) {}
        })
        // Text-to-speech gets 2 s to start; after that the words go to a notification instead.
        main.postDelayed({ if (ready == null) started(false) }, 2_000)
    }

    /** Queue `text`; `onDone` runs when it has been spoken (or shown, if speech is unavailable). */
    fun say(text: String, onDone: (() -> Unit)? = null) {
        when (ready) {
            null -> waiting += text to onDone
            false -> { notify(text); onDone?.invoke() }
            true -> enqueue(text, onDone)
        }
    }

    /** Barge-in: silence now, drop everything queued, run no callbacks. */
    fun stop() {
        waiting.clear()
        callbacks.clear()
        tts.stop()
        audio.abandonAudioFocusRequest(focus)
    }

    fun shutdown() {
        stop()
        tts.shutdown()
    }

    private fun started(ok: Boolean) {
        if (ready != null) return
        ready = ok
        val queued = waiting.toList()
        waiting.clear()
        queued.forEach { (text, done) -> say(text, done) }
    }

    private fun enqueue(text: String, onDone: (() -> Unit)?) {
        if (callbacks.isEmpty()) audio.requestAudioFocus(focus)
        val id = "u${next++}"
        callbacks[id] = onDone
        tts.speak(text, TextToSpeech.QUEUE_ADD, null, id)
    }

    private fun finished(id: String) {
        if (!callbacks.containsKey(id)) return // stopped: its callback was dropped on purpose
        val done = callbacks.remove(id)
        if (callbacks.isEmpty()) audio.abandonAudioFocusRequest(focus)
        done?.invoke()
    }

    private fun notify(text: String) {
        val nm = app.getSystemService(NotificationManager::class.java)
        nm.createNotificationChannel(NotificationChannel("speech", "Spoken answers", NotificationManager.IMPORTANCE_DEFAULT))
        nm.notify(4, Notification.Builder(app, "speech")
            .setSmallIcon(android.R.drawable.ic_btn_speak_now)
            .setContentTitle("Voice")
            .setContentText(text)
            .setStyle(Notification.BigTextStyle().bigText(text))
            .setAutoCancel(true)
            .build())
    }
}
```

Design notes:
- **Barge-in drops the callbacks.** `finished()` ignores an utterance whose callback was dropped, so a stopped answer can never open the listening window afterwards.
- **Audio focus:** `AUDIOFOCUS_GAIN_TRANSIENT_MAY_DUCK` lowers music rather than pausing it.
- **Fallback:** if text-to-speech isn't ready after 2 s, the words go to a notification (spec, failure handling).

- [ ] **Step 2: Write `ElaborateWindow.kt`**

```kotlin
package lmf.voice.app

import android.Manifest
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.speech.RecognitionListener
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import lmf.voice.core.ElaborateMatcher

/**
 * After a brief answer, listen about 4 s for "elaborate", with on-device recognition only. With
 * no mic permission or no on-device recogniser there is no window: it closes silently. Main thread.
 */
class ElaborateWindow(private val context: Context) {
    private val main = Handler(Looper.getMainLooper())
    private var recognizer: SpeechRecognizer? = null
    private var close: ((Boolean) -> Unit)? = null

    fun listen(onElaborate: () -> Unit, onClosed: () -> Unit) {
        if (context.checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED ||
            !SpeechRecognizer.isOnDeviceRecognitionAvailable(context)) {
            onClosed()
            return
        }
        val r = SpeechRecognizer.createOnDeviceSpeechRecognizer(context)
        recognizer = r
        val timeout = Runnable { finish(false) }
        close = { matched ->
            main.removeCallbacks(timeout)
            r.destroy()
            recognizer = null
            close = null
            if (matched) onElaborate() else onClosed()
        }
        r.setRecognitionListener(object : RecognitionListener {
            override fun onResults(results: Bundle?) = finish(heard(results))
            override fun onPartialResults(partial: Bundle?) { if (heard(partial)) finish(true) }
            override fun onError(error: Int) = finish(false)
            override fun onReadyForSpeech(params: Bundle?) {}
            override fun onBeginningOfSpeech() {}
            override fun onRmsChanged(rmsdB: Float) {}
            override fun onBufferReceived(buffer: ByteArray?) {}
            override fun onEndOfSpeech() {}
            override fun onEvent(eventType: Int, params: Bundle?) {}
        })
        r.startListening(Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH)
            .putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
            .putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, true)
            .putExtra(RecognizerIntent.EXTRA_MAX_RESULTS, 5))
        main.postDelayed(timeout, 4_000)
    }

    /** Barge-in or teardown: close without acting on anything heard. */
    fun cancel() {
        recognizer?.cancel()
        close = null
        recognizer?.destroy()
        recognizer = null
    }

    private fun finish(matched: Boolean) {
        close?.invoke(matched)
    }

    private fun heard(b: Bundle?) =
        ElaborateMatcher.matches(b?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION) ?: emptyList())
}
```

Privacy:
- Recognition is **on-device only**. There is no fallback to a network recogniser, and nothing heard is stored.
- No mic permission means no window at all.
- The partial-results check closes the window the moment "elaborate" is heard, rather than waiting for silence.

- [ ] **Step 3: Build and lint**

Run: `… :app:lintDebug :app:assembleDebug`
Expected: `BUILD SUCCESSFUL`, lint `0 errors`.

- [ ] **Step 4: Commit**

```bash
git add features/voice-capture/android/app/src/main/kotlin/lmf/voice/app/{Speaker,ElaborateWindow}.kt
git commit -m "feat(voice-capture): interruptible speaker and an on-device 'elaborate' window"
```

---

### Task 4: The triggers, the slot, and the live line

**Files:**
- Create: `app/src/main/kotlin/lmf/voice/app/AssistActivity.kt`, `app/src/main/kotlin/lmf/voice/app/SlotTileService.kt`
- Modify: `CaptureService.kt`, `SegmentSync.kt`, `SettingsActivity.kt`, `app/src/main/AndroidManifest.xml`

**Interfaces:**
- Consumes:
  - Task 1: `LiveLine`, `MapSpeech`, `Quickhacks`, `TimePhrasing`;
  - Task 2: `Prefs.*`, `MapClient`, `MapCache`;
  - Task 3: `Speaker`, `ElaborateWindow`.
- Produces:
  - `CaptureService.live(context): LiveStatus`;
  - `SegmentSync.pendingIn(dir: File): Int`;
  - `AssistActivity`, which handles `android.intent.action.ASSIST` and is `singleTask`;
  - `SlotTileService`.

- [ ] **Step 1: The live line reads fresh counts**

`SegmentSync.kt`:

```diff
--- a/features/voice-capture/android/app/src/main/kotlin/lmf/voice/app/SegmentSync.kt
+++ b/features/voice-capture/android/app/src/main/kotlin/lmf/voice/app/SegmentSync.kt
@@ -38,7 +38,12 @@
         return confirmed
     }
 
-    fun pendingCount(): Int = dir.listFiles { f -> f.name.endsWith(".json") }?.size ?: 0
+    fun pendingCount(): Int = pendingIn(dir)
+
+    companion object {
+        /** Segments written but not yet confirmed by the base: one metadata file each. */
+        fun pendingIn(dir: File): Int = dir.listFiles { f -> f.name.endsWith(".json") }?.size ?: 0
+    }
 
     private fun put(url: String, body: ByteArray, sha: String?): Int? = try {
         val c = URL(url).openConnection() as HttpURLConnection
```

`CaptureService.kt`:

```diff
--- a/features/voice-capture/android/app/src/main/kotlin/lmf/voice/app/CaptureService.kt
+++ b/features/voice-capture/android/app/src/main/kotlin/lmf/voice/app/CaptureService.kt
@@ -27,6 +27,7 @@
 import lmf.voice.core.EffectSink
 import lmf.voice.core.FrameTee
 import lmf.voice.core.HomeTracker
+import lmf.voice.core.LiveStatus
 import lmf.voice.core.Mode
 import lmf.voice.core.ModeDisplay
 import lmf.voice.core.ModeState
@@ -54,6 +55,20 @@
         private const val MIN_FREE_BYTES = 200L * 1024 * 1024
         private const val WAKE_LEASE_MS = 10 * 60_000L
 
+        /** Whether the phone is home, as of the last state change. Written on the agent thread. */
+        @Volatile private var atHome = false
+
+        /**
+         * What the spoken live line reads (AssistActivity). The mode and place are the agent's;
+         * the counts are read from disk now, so they are never staler than the files.
+         */
+        fun live(context: Context): LiveStatus {
+            val dir = File(context.filesDir, "segments")
+            return LiveStatus(current, atHome, SegmentSync.pendingIn(dir), keptAsideIn(dir))
+        }
+
+        private fun keptAsideIn(dir: File) = listOf("quarantine", "orphans").sumOf { File(dir, it).list()?.size ?: 0 }
+
         /** What the tile shows. Written on the agent thread, read by the tile. */
         @Volatile var current: ModeState? = null
             private set
@@ -200,6 +215,7 @@
 
     override fun stateChanged(state: ModeState, atHome: Boolean) {
         current = state
+        Companion.atHome = atHome
         val nm = getSystemService(NotificationManager::class.java)
         nm.notify(NOTE_ONGOING, ongoing(ModeDisplay.title(state), ModeDisplay.detail(state, atHome) + backlog()))
         TileService.requestListeningState(this, android.content.ComponentName(this, ModeTileService::class.java))
@@ -207,9 +223,8 @@
 
     /** " · 3 waiting to sync · 1 kept aside", so kept segments stay visible, not just alerted once. */
     private fun backlog(): String {
-        val dir = File(filesDir, "segments")
         val waiting = sync.pendingCount()
-        val kept = listOf("quarantine", "orphans").sumOf { File(dir, it).list()?.size ?: 0 }
+        val kept = keptAsideIn(File(filesDir, "segments"))
         return (if (waiting > 0) " · $waiting waiting to sync" else "") + (if (kept > 0) " · $kept kept aside" else "")
     }
 
```

Why: the counts are read when spoken, not cached at a mode change. Caching them made them go stale as sync drained, which was caught in review before writing (remediation R1).

- [ ] **Step 2: Write `AssistActivity.kt`**

```kotlin
package lmf.voice.app

import android.app.Activity
import android.content.Intent
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.text.format.DateFormat
import lmf.voice.core.LiveLine
import lmf.voice.core.MapSpeech
import lmf.voice.core.Quickhacks
import lmf.voice.core.TimePhrasing
import java.time.LocalTime
import java.time.ZonedDateTime
import java.util.concurrent.Executors

/**
 * Runs the Quickhack in the hold slot. No screen. Launched by the side-button hold (as the
 * default digital assistant, ACTION_ASSIST) or by the slot tile. It stays open, invisibly, until
 * the answer and any "elaborate" window are over: Android only lets a foreground app use the mic.
 * A second press while it is speaking stops it at once and runs nothing (barge-in).
 */
class AssistActivity : Activity() {
    private val main = Handler(Looper.getMainLooper())
    private val net = Executors.newSingleThreadExecutor()
    private lateinit var prefs: Prefs
    private lateinit var speaker: Speaker
    private lateinit var window: ElaborateWindow
    private lateinit var cache: MapCache
    private var busy = false

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        prefs = Prefs(this)
        speaker = Speaker(this)
        window = ElaborateWindow(this)
        cache = MapCache(this)
        run()
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        if (busy) {
            speaker.stop()
            window.cancel()
            done()
        } else {
            run()
        }
    }

    override fun onDestroy() {
        window.cancel()
        speaker.shutdown()
        net.shutdownNow()
        super.onDestroy()
    }

    private fun run() {
        busy = true
        val live = CaptureService.live(this)
        when (Quickhacks.resolve(prefs.holdSlot)) {
            "time" -> speaker.say(TimePhrasing.say(LocalTime.now(), DateFormat.is24HourFormat(this))) { done() }
            "status" -> speaker.say(LiveLine.status(live)) { done() }
            else -> {
                speaker.say(LiveLine.text(live)) // phone-local: spoken while the map is fetched
                map(verbose = false) { listenForMore() }
            }
        }
    }

    /** Fetch, cache on success, and speak fresh, aged or nothing. */
    private fun map(verbose: Boolean, then: () -> Unit) {
        val client = MapClient(prefs)
        net.execute {
            val r = client.get(verbose)
            if (r.map != null) cache.save(verbose, r.map)
            val words = MapSpeech.words(r.fetch, r.map, cache.load(verbose), ZonedDateTime.now(),
                DateFormat.is24HourFormat(this), verbose)
            main.post { if (busy) speaker.say(words) { then() } }
        }
    }

    private fun listenForMore() {
        window.listen(onElaborate = { map(verbose = true) { done() } }, onClosed = { done() })
    }

    private fun done() {
        busy = false
        finish()
    }
}
```

- [ ] **Step 3: Write `SlotTileService.kt`**

```kotlin
package lmf.voice.app

import android.annotation.SuppressLint
import android.app.PendingIntent
import android.content.Intent
import android.os.Build
import android.service.quicksettings.Tile
import android.service.quicksettings.TileService
import lmf.voice.core.Quickhacks

/** Quick-settings tile that runs the hold slot's Quickhack: the fallback when the side key can't. */
class SlotTileService : TileService() {
    override fun onStartListening() {
        val tile = qsTile ?: return
        tile.state = Tile.STATE_INACTIVE
        tile.label = "Say: ${Quickhacks.resolve(Prefs(this).holdSlot)}"
        tile.updateTile()
    }

    @SuppressLint("StartActivityAndCollapseDeprecated")
    override fun onClick() {
        val intent = Intent(this, AssistActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        if (Build.VERSION.SDK_INT >= 34) {
            startActivityAndCollapse(PendingIntent.getActivity(this, 0, intent, PendingIntent.FLAG_IMMUTABLE))
        } else {
            @Suppress("DEPRECATION")
            startActivityAndCollapse(intent)
        }
    }
}
```

- [ ] **Step 4: Settings: the cockpit and the slot**

```diff
--- a/features/voice-capture/android/app/src/main/kotlin/lmf/voice/app/SettingsActivity.kt
+++ b/features/voice-capture/android/app/src/main/kotlin/lmf/voice/app/SettingsActivity.kt
@@ -12,6 +12,7 @@
 import android.widget.LinearLayout
 import android.widget.Switch
 import android.widget.TextView
+import lmf.voice.core.Quickhacks
 
 /** Configuration and start/stop. Built in code: no layouts, no AndroidX. */
 class SettingsActivity : Activity() {
@@ -26,6 +27,14 @@
             setText(prefs.token)
             inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD
         }
+        val cockpitUrl = EditText(this).apply { hint = "Cockpit URL for the day map, e.g. http://192.0.2.8:9100"; setText(prefs.cockpitUrl) }
+        val cockpitUser = EditText(this).apply { hint = "Cockpit user"; setText(prefs.cockpitUser) }
+        val cockpitPassword = EditText(this).apply {
+            hint = "Cockpit password"
+            setText(prefs.cockpitPassword)
+            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD
+        }
+        val slot = EditText(this).apply { hint = "Hold runs: " + Quickhacks.names.joinToString(", "); setText(prefs.holdSlot) }
         val passive = Switch(this).apply { text = "Passive enabled (consent obtained)"; isChecked = prefs.passiveEnabled }
         val status = TextView(this)
         val save = Button(this).apply {
@@ -34,7 +43,12 @@
                 prefs.baseUrl = url.text.toString()
                 prefs.token = token.text.toString()
                 prefs.passiveEnabled = passive.isChecked
-                status.text = "Saved."
+                prefs.cockpitUrl = cockpitUrl.text.toString()
+                prefs.cockpitUser = cockpitUser.text.toString()
+                prefs.cockpitPassword = cockpitPassword.text.toString()
+                prefs.holdSlot = slot.text.toString()
+                // An unknown name falls back to map; say so rather than let it look accepted.
+                status.text = "Saved. Hold runs: ${Quickhacks.resolve(prefs.holdSlot)}."
             }
         }
         val start = Button(this).apply {
@@ -48,7 +62,7 @@
         setContentView(LinearLayout(this).apply {
             orientation = LinearLayout.VERTICAL
             setPadding(48, 96, 48, 48)
-            listOf(url, token, passive, save, start, stop, status).forEach(::addView)
+            listOf(url, token, passive, cockpitUrl, cockpitUser, cockpitPassword, slot, save, start, stop, status).forEach(::addView)
         })
     }
 
```

- [ ] **Step 5: Manifest**

```diff
--- a/features/voice-capture/android/app/src/main/AndroidManifest.xml
+++ b/features/voice-capture/android/app/src/main/AndroidManifest.xml
@@ -43,6 +43,34 @@
             android:taskAffinity=""
             android:theme="@android:style/Theme.Translucent.NoTitleBar" />
 
+        <!-- The day map's trigger (specs/004-voice-capture-stage0/2026-10-01-day-map-phone-design.md).
+             ASSIST makes the app selectable as the default digital assistant, which One UI binds to the
+             side-button hold. It runs the hold slot's Quickhack and nothing else; it records nothing
+             except during the "elaborate" window, and only with the mic permission granted. -->
+        <activity
+            android:name=".AssistActivity"
+            android:exported="true"
+            android:launchMode="singleTask"
+            android:excludeFromRecents="true"
+            android:taskAffinity=""
+            android:theme="@android:style/Theme.Translucent.NoTitleBar">
+            <intent-filter>
+                <action android:name="android.intent.action.ASSIST" />
+                <category android:name="android.intent.category.DEFAULT" />
+            </intent-filter>
+        </activity>
+
+        <service
+            android:name=".SlotTileService"
+            android:exported="true"
+            android:icon="@android:drawable/ic_btn_speak_now"
+            android:label="Say"
+            android:permission="android.permission.BIND_QUICK_SETTINGS_TILE">
+            <intent-filter>
+                <action android:name="android.service.quicksettings.action.QS_TILE" />
+            </intent-filter>
+        </service>
+
         <service
             android:name=".CaptureService"
             android:exported="false"
```

Security:
- `AssistActivity` must be exported for the system to launch it, so any app on the phone could start it. The worst case is that it speaks the map aloud, or opens a 4 s window that matches only "elaborate" and stores nothing.
- It cannot toggle recording; `ToggleActivity` keeps its signature permission.

- [ ] **Step 6: Build, lint, and the full core suite**

Run: `… :app:lintDebug :app:assembleDebug :core:test --rerun`
Expected: `BUILD SUCCESSFUL`; lint `0 errors, 11 warnings`; core 83 tests, 0 failures; `app/build/outputs/apk/debug/app-debug.apk` about 2.9 MB.

- [ ] **Step 7: Commit**

```bash
git add features/voice-capture/android/app
git commit -m "feat(voice-capture): the hold slot — AssistActivity (side-button hold), a tile, settings, and a live line read fresh"
```

---

### Task 5: Spec and docs

**Files:**
- Modify: `specs/004-voice-capture-stage0/spec.md` (FR-032; revision history), `features/voice-capture/README.md`

- [ ] **Step 1: Amend FR-032**

In `spec.md`, replace

```
- **FR-032**: The system MUST hold audio focus from trigger press until the spoken response completes, and release it afterwards.
```

with

```
- **FR-032**: *(Amended 2026-10-01, day map design.)* The system MUST hold audio focus while a spoken response plays and MUST release it when the response completes **or is interrupted**. A trigger press during a spoken response MUST stop it at once and start nothing else (barge-in).
```

- [ ] **Step 2: Revision history**

Under `## Revision history`, add as the first entry:

```
- **2026-10-01** — FR-032 amended: barge-in (any trigger press stops a spoken response; focus released on completion or interruption). Day map, phone side designed in `2026-10-01-day-map-phone-design.md`: a hold slot (`map`, `status`, `time`), the cockpit's `/api/map` spoken after the phone's live line, a cache spoken age first, and an on-device "elaborate" window.
```

- [ ] **Step 3: README**

In `features/voice-capture/README.md`, add after the `## Build and test` section:

```markdown
## The day map (phone)

The side-button hold, or the **Say** quick-settings tile, runs the Quickhack in the hold slot (Settings: `map`, `status` or `time`). `map` speaks the phone's live line, then the cockpit's `/api/map` brief. A press while speaking stops it. After a brief, saying "elaborate" within about 4 seconds gets the verbose map (on-device recognition, mic permission required).

To make the hold work: Settings → Apps → Default apps → Digital assistant app → **Voice capture**, then Side button → Press and hold → Digital assistant. Cockpit URL and login go in the app's Settings, or by `adb run-as lmf.voice.app` into `shared_prefs/voice.xml`, never through chat.

Design: `specs/004-voice-capture-stage0/2026-10-01-day-map-phone-design.md`.
```

- [ ] **Step 4: Commit**

```bash
git add specs/004-voice-capture-stage0/spec.md features/voice-capture/README.md
git commit -m "docs(voice-capture): FR-032 barge-in; the day map in the README"
```

---

### Task 6: On the A16 (tonight)

Operator-run, with the phone on USB. Under tonight's grant the phone mic is allowed for testing. **Give each step in full first; the operator says "go".**

- [ ] **Step 1: Install.** `~/Android/sdk/platform-tools/adb install -r features/voice-capture/android/app/build/outputs/apk/debug/app-debug.apk`
- [ ] **Step 2: Configure.**
  - Settings: Cockpit URL `http://192.0.2.8:9100`; the cockpit login is typed by the operator on the phone.
  - Hold runs: `map`. Save. Expected: *"Saved. Hold runs: map."*
- [ ] **Step 3: The side-button hold** (the spec's first unverified item).
  - Set Voice capture as the default digital assistant, then the side button's press-and-hold to the digital assistant.
  - Hold. Expected: the live line, then the brief map, spoken.
  - **If One UI won't offer the app**, record exactly what it offers and continue with the tile.
  - **3b, barge-in:** hold again while it's speaking; it stops at once. Hold during the listening window; it closes and nothing is said.
- [ ] **Step 4: The tile.** Add **Say** to quick settings and tap it. Expected: the same as the hold.
- [ ] **Step 5: Cached, age first.** Turn Wi-Fi and mobile data off (or stop the cockpit only if the operator agrees). Hold. Expected: *"… From 7:40 this evening: …"*, using the cache from step 3.
- [ ] **Step 6: The slot.**
  - Set Hold runs to `time`: hold → *"It's 8:15 PM."*
  - Set it to `status`: hold → *"Passive, home. Open mic."* (or *"Voice capture isn't running."*).
  - Set it to `weather`: Settings says *"Hold runs: map."*
- [ ] **Step 7: "Elaborate"** (phone mic, tonight's grant; mic permission on).
  - Hold, wait for the brief to end, and say "elaborate". Expected: the verbose map.
  - Repeat with **Passive recording**. Expected: either it works, or the window closes silently. Record which, since it decides whether Passive and the window can share the mic.
- [ ] **Step 8: Record the results** in the vault's `Hardware/wearable-rig.md`, marking what was witnessed and what was attested, and set the mic permission as the operator wants it after tonight.

---

## Remediation ledger (on contact)

- **R1: stale spoken counts.** The first build cached the backlog in `CaptureService` at each mode change. **Fixed now** (Task 4): `CaptureService.live(context)` reads the counts from disk; `SegmentSync.pendingIn` and `keptAsideIn` are shared with the notification's backlog text, so there is one counting rule, not two.
- **R2: `micName` duplication avoided.** `ModeDisplay.micName` was made public instead of copying the mic names into `LiveLine`. **Fixed now** (Task 1).
- **Seeded, not built** (spec): background cache refresh; the full Quickhack vocabulary via the same matcher; "elaborate" after any brief answer.
