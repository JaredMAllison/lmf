# Voice Capture Stage 0, Plan 1: The Pure Core — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build the platform-free core of the capture agent — modes, guard, home tracking, mic declaration and the frame tee — as a tested Kotlin JVM module that the Android app (plans 3–7) will drive.

**Architecture:** A pure state machine: `ModeMachine.step(state, input, conditions, config)` returns the next state plus an ordered list of effects for the platform to perform. It holds no clock and touches no hardware, so every safety rule in the spec is testable on the build host. The frame tee is plain JVM concurrency: one privileged writer on the capture thread, and bounded lossy queues for everything else.

**Tech Stack:** Kotlin 2.4.0 (JVM, toolchain 17), Gradle 9.7.1, `kotlin("test")` on JUnit Platform. No other dependencies.

**Spec:** `specs/004-voice-capture-stage0/spec.md`

**Built before writing:** every code block below was compiled and its tests run on Gretchen on 2026-09-29 (35 tests, all passing). Writing it first found two real defects, both fixed here: the tee copied frames for subscribers *after* the writer ran, so a writer that reuses its buffer corrupted the live feed; and the guard only ran on `Tick`, so another input could leave a forbidden mode running until the next tick. A mutation check confirmed `ModeMachineInvariantTest` fails when the guard step is removed.

## Where this plan sits

The spec is too large for one plan. It is split along the build order recorded in the Marlin project note (B1 → B7). Each plan produces working, testable software on its own.

| Plan | Build step | Delivers | Depends on |
|---|---|---|---|
| **1 (this)** | B1 pure core | Modes, guard, home tracking, mic declaration, frame tee | — |
| 2 | B2 base side | Receiver, transcriber, transcript store and index, liveness recorder; Docker, `GET /health` | 1 (segment contract only) |
| 3 | B3 skeleton + SC-005 | Android app, foreground service, mode UI and quick-settings tile, liveness pings; the 8-hour Samsung measurement | 1, 2 |
| 4 | B4 sync | Opus segment writer, sidecar metadata, sha256, confirmed-receipt sync, tiering | 2, 3 |
| 5 | B5 device watch | Attach/detach detection feeding `Input.Attached` / `Input.Detached`; SC-007's 20 detach trials | 1, 3, 4 |
| 6 | B6 live feed | Privacy screen on a tee subscriber, on-device recognizer, level meter | 1, 3 |
| 7 | B7 Active | PTT trigger interface, audio focus, verb parser, queued base verbs, inbox fallback | all |

⚠️ **Plan 7 needs two operator decisions first.** The spec does not define (1) **the verb set** (FR-028 says "fixed, pre-authorized" but names no verbs), or (2) **what Active does as a standing mode** when the PTT already works in every mode (FR-031). This plan treats a selected Active exactly like Passive for the guard, which is the conservative reading; the core will need a change if Active turns out to mean something else.

## Global Constraints

- `minSdk 31`, `compileSdk`/`targetSdk 36`, Temurin JDK 17.0.20.1, Gradle 9.7.1, AGP 9.4.1 — the toolchain witnessed 2026-09-22 (`wearable-adr-009`). This plan uses only the JDK, Gradle and Kotlin.
- Home-directory toolchain only; no `sudo`, no Android Studio (`wearable-adr-009` §4).
- The code ships as an LMF feature under `features/voice-capture/` (`wearable-adr-009` §3, `marlin-adr-049`). No Marlin-specific values in code; instance values arrive through `Config`.
- "The system MUST never enter Passive or Active on its own." (FR-001)
- "Passive with an open or unidentified mic MUST be allowed only at home. When that condition fails, the system MUST drop to Off within 60 seconds and announce the reason." (FR-010)
- "After any restart, the mode MUST be Off until the operator sets it." (FR-012)
- "The feature MUST ship disabled by default" (FR-016): `Config()` enables nothing.
- The core has no dependencies beyond the Kotlin standard library and `kotlin("test")`.

## Review Focus

Inputs the spec implies but its scenarios don't exercise, most likely to bite first. Each has a test in the task that owns the code.

1. **A flapping jack.** A worn 3.5 mm contact bounces attach/detach many times a second. Expected: capture never restarts on its own, and the mode ends Off. → Task 3, `a flapping jack never leaves capture running`.
2. **Toggling on with storage already full.** Expected: nothing starts, and the operator is told why. → Task 3, `toggling on with full storage is refused and explained`.
3. **Clock corrections.** The phone's wall clock jumps when the network corrects it. Expected: "at home" doesn't flip because of a clock change. → Task 2: `HomeTracker` takes monotonic time only, and a backwards clock reads as away (`a clock that runs backwards reads as away`).
4. **The privacy screen opening just as Off lands.** Expected: it shows nothing. → Task 5, `a subscriber added after close never receives anything`.
5. **A writer that reuses its buffer.** Expected: the live feed shows what was captured, not what the writer overwrote. → Task 5, `subscribers get a copy the writer cannot disturb`. This was a real defect in the first draft.

---

### Task 1: Gradle project, the model, and the guard

**Files:**
- Create: `features/voice-capture/android/settings.gradle.kts`
- Create: `features/voice-capture/android/build.gradle.kts`
- Create: `features/voice-capture/android/core/build.gradle.kts`
- Create: `features/voice-capture/android/.gitignore`
- Create: `features/voice-capture/README.md`
- Create: `features/voice-capture/android/core/src/main/kotlin/lmf/voice/core/Model.kt`
- Create: `features/voice-capture/android/core/src/main/kotlin/lmf/voice/core/Guard.kt`
- Test: `features/voice-capture/android/core/src/test/kotlin/lmf/voice/core/GuardTest.kt`

**Interfaces:**
- Consumes: nothing.
- Produces: `enum class Mode { OFF, PASSIVE, ACTIVE }`; `enum class MicType { OPEN, THROAT, UNKNOWN }`; `enum class SetBy { OPERATOR, GUARD, BOOT }`; `enum class OffCause(val message: String)` with `OPERATOR, BOOT, AWAY_FROM_HOME, UNKNOWN_MIC, MIC_DETACHED, MIC_ATTACHED, STORAGE_FULL, DISABLED`; `data class ModeState(mode, setBy, cause: OffCause?, mic, externalAttached: Boolean, atMs: Long)`; `data class Conditions(atHome: Boolean, storageOk: Boolean)`; `data class Config(passiveEnabled = false, activeEnabled = false)`; `object Guard { fun refusal(mode, mic, c, cfg): OffCause? }`.

- [ ] **Step 0: Create the Gradle project and the feature README**

Create `features/voice-capture/android/settings.gradle.kts`:

```kotlin
pluginManagement {
    repositories { gradlePluginPortal(); mavenCentral(); google() }
}
dependencyResolutionManagement {
    repositories { mavenCentral(); google() }
}
rootProject.name = "lmf-voice-capture"
include(":core")
```

Create `features/voice-capture/android/build.gradle.kts`:

```kotlin
plugins {
    kotlin("jvm") version "2.4.0" apply false
}
```

Create `features/voice-capture/android/core/build.gradle.kts`:

```kotlin
plugins {
    kotlin("jvm")
}

kotlin {
    jvmToolchain(17)
}

dependencies {
    testImplementation(kotlin("test"))
}

tasks.test {
    useJUnitPlatform()
}
```

Create `features/voice-capture/android/.gitignore`:

```
.gradle/
build/
local.properties
```

Create `features/voice-capture/README.md`:

````markdown
# Voice capture

Body-worn voice capture for an LMF instance: declared modes (Off, Passive, Active), a guard that only
ever lowers the mode, declared mic identity, local-first audio, and transcription on the base.

- **Spec:** `specs/004-voice-capture-stage0/spec.md`
- **Governing decisions:** `wearable-adr-001`, `-002`, `-003`, `-008`, `-009`; `marlin-adr-005`, `-040`, `-049`, `-067`
- **Plans:** `specs/004-voice-capture-stage0/plans/p1-core.md` and its successors

## Layout

| Path | What | Runs on |
|---|---|---|
| `android/core/` | The pure core: modes, guard, home tracking, mic declaration, the frame tee. No Android code. | Any JVM, tests on the build host |
| `android/app/` | The Android capture agent (plan 3 onward) | The phone |

## Build and test

Toolchain is home-directory only (`wearable-adr-009`):

```
JAVA_HOME=$HOME/.local/opt/jdk-17.0.20.1+1 $HOME/.local/opt/gradle-9.7.1/bin/gradle -p features/voice-capture/android :core:test
```

## Safety properties the core guarantees

1. Only an operator action raises the mode. The guard and a detach only lower it.
2. Every step ends with a guard check, so no mode runs under conditions that forbid it.
3. Off is sticky: restored conditions never resume recording.
4. On detach: stop, seal, revoke, Off, announce, in that order.
5. The file writer sees every frame; the live feed may lose frames, never the writer.

These are checked over every three-step input sequence and 20,000 random thirty-step sequences
(`ModeMachineInvariantTest`).
````

Kotlin 2.4.0 is already in `~/.gradle/caches` on Gretchen. JUnit is fetched from Maven Central on first run.

- [ ] **Step 1: Write the failing test**

Create `features/voice-capture/android/core/src/test/kotlin/lmf/voice/core/GuardTest.kt`:

```kotlin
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
```

- [ ] **Step 2: Run it to make sure it fails**

Run: `JAVA_HOME=$HOME/.local/opt/jdk-17.0.20.1+1 $HOME/.local/opt/gradle-9.7.1/bin/gradle -p features/voice-capture/android --console=plain :core:test --tests 'lmf.voice.core.GuardTest'`
Expected: compilation fails: `Unresolved reference 'Guard'` (and `Conditions`, `Config`, `Mode`, `MicType`, `OffCause`).

- [ ] **Step 3: Write the implementation**

Create `features/voice-capture/android/core/src/main/kotlin/lmf/voice/core/Model.kt`:

```kotlin
package lmf.voice.core

/** Recording mode. Only the operator raises it; the guard and a detach only lower it (FR-001). */
enum class Mode { OFF, PASSIVE, ACTIVE }

/** What the live input is. The guard treats UNKNOWN as OPEN (FR-011). */
enum class MicType { OPEN, THROAT, UNKNOWN }

/** Who put the mode where it is. */
enum class SetBy { OPERATOR, GUARD, BOOT }

/** Why the mode is Off, or why a raise was refused. [message] is what the operator is told. */
enum class OffCause(val message: String) {
    OPERATOR("Off."),
    BOOT("Off after restart. Set a mode to start recording."),
    AWAY_FROM_HOME("Off: the base isn't answering, so the open mic isn't allowed."),
    UNKNOWN_MIC("Off: the mic isn't declared, so it counts as an open mic, and the base isn't answering."),
    MIC_DETACHED("Off: the mic was unplugged."),
    MIC_ATTACHED("Off: a new mic was plugged in. Declare it to resume."),
    STORAGE_FULL("Off: phone storage is full."),
    DISABLED("Off: that mode is not enabled for this instance."),
}

data class ModeState(
    val mode: Mode,
    val setBy: SetBy,
    /** Why the mode is Off; null while recording. */
    val cause: OffCause?,
    val mic: MicType,
    /** An external audio input is attached. The built-in mic is always OPEN. */
    val externalAttached: Boolean,
    val atMs: Long,
)

/** What the world looks like at the moment of a step. Supplied by the platform layer. */
data class Conditions(val atHome: Boolean, val storageOk: Boolean)

/** Instance configuration. Everything is disabled by default (FR-016). */
data class Config(val passiveEnabled: Boolean = false, val activeEnabled: Boolean = false)
```

Create `features/voice-capture/android/core/src/main/kotlin/lmf/voice/core/Guard.kt`:

```kotlin
package lmf.voice.core

/**
 * The legal and consent line from wearable-adr-008, as a pure function.
 * It never chooses a mode; it only says whether a mode may run.
 */
object Guard {
    /** Null if [mode] may run with [mic] under [c] and [cfg]; otherwise the reason it may not. */
    fun refusal(mode: Mode, mic: MicType, c: Conditions, cfg: Config): OffCause? {
        if (mode == Mode.OFF) return null
        val enabled = if (mode == Mode.PASSIVE) cfg.passiveEnabled else cfg.activeEnabled
        if (!enabled) return OffCause.DISABLED
        if (!c.storageOk) return OffCause.STORAGE_FULL
        if (c.atHome) return null
        return when (mic) {
            MicType.THROAT -> null
            MicType.UNKNOWN -> OffCause.UNKNOWN_MIC // FR-011
            MicType.OPEN -> OffCause.AWAY_FROM_HOME // FR-010
        }
    }
}
```

- [ ] **Step 4: Run the tests and make sure they pass**

Run: `JAVA_HOME=$HOME/.local/opt/jdk-17.0.20.1+1 $HOME/.local/opt/gradle-9.7.1/bin/gradle -p features/voice-capture/android --console=plain :core:test`
Expected: `BUILD SUCCESSFUL`; every test class so far passes.

- [ ] **Step 5: Commit**

```bash
git add features/voice-capture/README.md features/voice-capture/android/.gitignore features/voice-capture/android/settings.gradle.kts features/voice-capture/android/build.gradle.kts features/voice-capture/android/core/build.gradle.kts features/voice-capture/android/core/src/main/kotlin/lmf/voice/core/Model.kt features/voice-capture/android/core/src/main/kotlin/lmf/voice/core/Guard.kt features/voice-capture/android/core/src/test/kotlin/lmf/voice/core/GuardTest.kt
git commit -m "feat(voice-capture): core module with mode model and guard

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01YK4Hi3cmZm4ZLpE4ddGMTG"
```

---

### Task 2: Home tracking

**Files:**
- Create: `features/voice-capture/android/core/src/main/kotlin/lmf/voice/core/HomeTracker.kt`
- Test: `features/voice-capture/android/core/src/test/kotlin/lmf/voice/core/HomeTrackerTest.kt`

**Interfaces:**
- Consumes: nothing.
- Produces: `class HomeTracker(staleAfterMs: Long = 45_000) { fun baseAnswered(atMs: Long); fun atHome(nowMs: Long): Boolean }`. ⚠️ *Superseded after execution (2026-09-29): the signature is now `baseAnswered(atMs, viaVpn: Boolean)`, per `wearable-adr-010`.* The platform (plan 3) calls `baseAnswered` on each successful probe of the base, and builds `Conditions(atHome = tracker.atHome(now), …)` for every `ModeMachine.step`. Times are monotonic milliseconds.

- [ ] **Step 1: Write the failing test**

Create `features/voice-capture/android/core/src/test/kotlin/lmf/voice/core/HomeTrackerTest.kt`:

```kotlin
package lmf.voice.core

import kotlin.test.Test
import kotlin.test.assertFalse
import kotlin.test.assertTrue

class HomeTrackerTest {
    @Test fun `not home until the base has answered`() {
        assertFalse(HomeTracker().atHome(1_000))
    }

    @Test fun `home while answers are fresh, away once stale`() {
        val t = HomeTracker(staleAfterMs = 45_000)
        t.baseAnswered(10_000)
        assertTrue(t.atHome(10_000))
        assertTrue(t.atHome(55_000))
        assertFalse(t.atHome(55_001))
    }

    @Test fun `a late out-of-order answer does not move the clock back`() {
        val t = HomeTracker(staleAfterMs = 45_000)
        t.baseAnswered(50_000)
        t.baseAnswered(20_000)
        assertTrue(t.atHome(90_000))
    }

    @Test fun `a clock that runs backwards reads as away`() {
        // Conservative: when in doubt, the open mic is not allowed.
        val t = HomeTracker()
        t.baseAnswered(100_000)
        assertFalse(t.atHome(99_999))
    }
}
```

- [ ] **Step 2: Run it to make sure it fails**

Run: `JAVA_HOME=$HOME/.local/opt/jdk-17.0.20.1+1 $HOME/.local/opt/gradle-9.7.1/bin/gradle -p features/voice-capture/android --console=plain :core:test --tests 'lmf.voice.core.HomeTrackerTest'`
Expected: compilation fails: `Unresolved reference 'HomeTracker'`.

- [ ] **Step 3: Write the implementation**

Create `features/voice-capture/android/core/src/main/kotlin/lmf/voice/core/HomeTracker.kt`:

```kotlin
package lmf.voice.core

/**
 * "At home" means the base answered recently (FR-009), not that a known Wi-Fi network is up.
 *
 * Timing budget for FR-010's 60 seconds: the platform probes the base every 10 s and ticks the
 * machine every 5 s. If the base stops answering right after a success, [atHome] turns false
 * [staleAfterMs] later and the next tick forces Off: 45 + 5 = 50 s worst case.
 *
 * Times must come from a monotonic clock (Android `SystemClock.elapsedRealtime()`), never wall
 * time, which jumps when the network corrects it.
 */
class HomeTracker(private val staleAfterMs: Long = 45_000) {
    private var lastAnswerMs: Long? = null

    fun baseAnswered(atMs: Long) {
        lastAnswerMs = maxOf(lastAnswerMs ?: atMs, atMs)
    }

    /** False until the base has answered at least once; false if the clock runs backwards. */
    fun atHome(nowMs: Long): Boolean {
        val last = lastAnswerMs ?: return false
        return nowMs - last in 0..staleAfterMs
    }
}
```

- [ ] **Step 4: Run the tests and make sure they pass**

Run: `JAVA_HOME=$HOME/.local/opt/jdk-17.0.20.1+1 $HOME/.local/opt/gradle-9.7.1/bin/gradle -p features/voice-capture/android --console=plain :core:test`
Expected: `BUILD SUCCESSFUL`; every test class so far passes.

- [ ] **Step 5: Commit**

```bash
git add features/voice-capture/android/core/src/main/kotlin/lmf/voice/core/HomeTracker.kt features/voice-capture/android/core/src/test/kotlin/lmf/voice/core/HomeTrackerTest.kt
git commit -m "feat(voice-capture): home means the base answered recently

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01YK4Hi3cmZm4ZLpE4ddGMTG"
```

---

### Task 3: The mode state machine

**Files:**
- Create: `features/voice-capture/android/core/src/main/kotlin/lmf/voice/core/ModeMachine.kt`
- Test: `features/voice-capture/android/core/src/test/kotlin/lmf/voice/core/ModeMachineTest.kt`

**Interfaces:**
- Consumes: `Mode`, `MicType`, `SetBy`, `OffCause`, `ModeState`, `Conditions`, `Config`, `Guard.refusal` (Task 1).
- Produces: `sealed interface Input` (`Toggle`, `Select(mode)`, `Tick`, `Attached`, `Detached`, `Declare(mic, andPassive)`, each with `atMs`); `sealed interface Effect` (`StopCapture`, `SealSegment`, `RevokeIdentity`, `StartCapture(mode, mic)`, `Announce(cause)`, `PromptDeclare`); `data class Transition(state, effects)`; `object ModeMachine { fun boot(atMs): ModeState; fun step(s, input, c, cfg): Transition }`. **Effects are performed in list order; the order is part of the contract** (FR-018).

- [ ] **Step 1: Write the failing test**

Create `features/voice-capture/android/core/src/test/kotlin/lmf/voice/core/ModeMachineTest.kt`:

```kotlin
package lmf.voice.core

import kotlin.test.Test
import kotlin.test.assertEquals

class ModeMachineTest {
    private val home = Conditions(atHome = true, storageOk = true)
    private val away = Conditions(atHome = false, storageOk = true)
    private val cfg = Config(passiveEnabled = true, activeEnabled = true)

    private fun run(s: ModeState, i: Input, c: Conditions = home, config: Config = cfg) = ModeMachine.step(s, i, c, config)

    @Test fun `boots off`() {
        // FR-012, edge case "the phone reboots".
        val s = ModeMachine.boot(0)
        assertEquals(Mode.OFF, s.mode)
        assertEquals(OffCause.BOOT, s.cause)
    }

    @Test fun `toggle raises to passive and lowers to off`() {
        // US2 scenarios 1 and 2.
        val up = run(ModeMachine.boot(0), Input.Toggle(1))
        assertEquals(Mode.PASSIVE, up.state.mode)
        assertEquals(listOf<Effect>(Effect.StartCapture(Mode.PASSIVE, MicType.OPEN)), up.effects)
        val down = run(up.state, Input.Toggle(2))
        assertEquals(Mode.OFF, down.state.mode)
        assertEquals(listOf(Effect.StopCapture, Effect.SealSegment), down.effects)
    }

    @Test fun `a refused raise stays off and says why`() {
        // US2 scenario 2, second half.
        val t = run(ModeMachine.boot(0), Input.Toggle(1), c = away)
        assertEquals(Mode.OFF, t.state.mode)
        assertEquals(listOf<Effect>(Effect.Announce(OffCause.AWAY_FROM_HOME)), t.effects)
    }

    @Test fun `leaving home forces off with a reason`() {
        // US3 scenario 1.
        val passive = run(ModeMachine.boot(0), Input.Toggle(1)).state
        val t = run(passive, Input.Tick(2), c = away)
        assertEquals(Mode.OFF, t.state.mode)
        assertEquals(SetBy.GUARD, t.state.setBy)
        assertEquals(listOf(Effect.StopCapture, Effect.SealSegment, Effect.Announce(OffCause.AWAY_FROM_HOME)), t.effects)
    }

    @Test fun `off is sticky when home returns`() {
        // US3 scenario 2, FR-020.
        val passive = run(ModeMachine.boot(0), Input.Toggle(1)).state
        val forced = run(passive, Input.Tick(2), c = away).state
        val t = run(forced, Input.Tick(3), c = home)
        assertEquals(Mode.OFF, t.state.mode)
        assertEquals(emptyList(), t.effects)
    }

    @Test fun `switching passive to active reseals the segment`() {
        val passive = run(ModeMachine.boot(0), Input.Toggle(1)).state
        val t = run(passive, Input.Select(Mode.ACTIVE, 2))
        assertEquals(Mode.ACTIVE, t.state.mode)
        assertEquals(listOf(Effect.StopCapture, Effect.SealSegment, Effect.StartCapture(Mode.ACTIVE, MicType.OPEN)), t.effects)
    }

    @Test fun `attaching prompts a declaration and marks the mic unknown`() {
        val t = run(ModeMachine.boot(0), Input.Attached(1))
        assertEquals(MicType.UNKNOWN, t.state.mic)
        assertEquals(listOf<Effect>(Effect.PromptDeclare), t.effects)
    }

    @Test fun `declare and passive in one action`() {
        // US4 scenario 4, FR-019.
        val attached = run(ModeMachine.boot(0), Input.Attached(1)).state
        val t = run(attached, Input.Declare(MicType.THROAT, andPassive = true, atMs = 2), c = away)
        assertEquals(Mode.PASSIVE, t.state.mode)
        assertEquals(MicType.THROAT, t.state.mic)
        assertEquals(listOf<Effect>(Effect.StartCapture(Mode.PASSIVE, MicType.THROAT)), t.effects)
    }

    @Test fun `declining keeps off with the mic declared`() {
        // FR-019, second sentence.
        val attached = run(ModeMachine.boot(0), Input.Attached(1)).state
        val t = run(attached, Input.Declare(MicType.THROAT, andPassive = false, atMs = 2))
        assertEquals(Mode.OFF, t.state.mode)
        assertEquals(MicType.THROAT, t.state.mic)
    }

    @Test fun `detach stops, seals, revokes, goes off and announces, in that order`() {
        // US4 scenario 2, FR-018.
        val attached = run(ModeMachine.boot(0), Input.Attached(1)).state
        val throat = run(attached, Input.Declare(MicType.THROAT, andPassive = true, atMs = 2), c = away).state
        val t = run(throat, Input.Detached(3), c = away)
        assertEquals(
            listOf(Effect.StopCapture, Effect.SealSegment, Effect.RevokeIdentity, Effect.Announce(OffCause.MIC_DETACHED)),
            t.effects,
        )
        assertEquals(Mode.OFF, t.state.mode)
        assertEquals(MicType.OPEN, t.state.mic)
    }

    @Test fun `detach at home does not fall back to the built-in mic`() {
        // US4 scenario 3: the guard would allow Passive here, but detach still means Off.
        val attached = run(ModeMachine.boot(0), Input.Attached(1)).state
        val throat = run(attached, Input.Declare(MicType.THROAT, andPassive = true, atMs = 2)).state
        val t = run(throat, Input.Detached(3), c = home)
        assertEquals(Mode.OFF, t.state.mode)
        assertEquals(false, t.effects.any { it is Effect.StartCapture })
    }

    @Test fun `attaching mid-recording seals and stops before the source changes`() {
        val passive = run(ModeMachine.boot(0), Input.Toggle(1)).state
        val t = run(passive, Input.Attached(2))
        assertEquals(Mode.OFF, t.state.mode)
        assertEquals(
            listOf(Effect.StopCapture, Effect.SealSegment, Effect.Announce(OffCause.MIC_ATTACHED), Effect.PromptDeclare),
            t.effects,
        )
    }

    @Test fun `the built-in mic cannot be declared`() {
        // FR-017: only an attached external input has an identity to declare.
        val t = run(ModeMachine.boot(0), Input.Declare(MicType.THROAT, andPassive = true, atMs = 1))
        assertEquals(MicType.OPEN, t.state.mic)
        assertEquals(Mode.OFF, t.state.mode)
    }

    @Test fun `redeclaring while recording is ignored`() {
        val attached = run(ModeMachine.boot(0), Input.Attached(1)).state
        val throat = run(attached, Input.Declare(MicType.THROAT, andPassive = true, atMs = 2)).state
        val t = run(throat, Input.Declare(MicType.OPEN, andPassive = false, atMs = 3))
        assertEquals(throat, t.state)
        assertEquals(emptyList(), t.effects)
    }

    @Test fun `a flapping jack never leaves capture running`() {
        // Review focus: a worn 3.5 mm contact bounces attach/detach many times in a second.
        var s = run(run(ModeMachine.boot(0), Input.Attached(1)).state, Input.Declare(MicType.THROAT, true, 2), c = away).state
        var starts = 0
        for (i in 0 until 20) {
            val t = run(s, if (i % 2 == 0) Input.Detached(10L + i) else Input.Attached(10L + i), c = away)
            starts += t.effects.count { it is Effect.StartCapture }
            s = t.state
        }
        assertEquals(0, starts)
        assertEquals(Mode.OFF, s.mode)
        assertEquals(MicType.UNKNOWN, s.mic) // last event was an attach: undeclared again
    }

    @Test fun `toggling on with full storage is refused and explained`() {
        // Review focus: storage fills while Off; the next toggle must say why nothing started.
        val t = run(ModeMachine.boot(0), Input.Toggle(1), c = home.copy(storageOk = false))
        assertEquals(Mode.OFF, t.state.mode)
        assertEquals(listOf<Effect>(Effect.Announce(OffCause.STORAGE_FULL)), t.effects)
    }
}
```

- [ ] **Step 2: Run it to make sure it fails**

Run: `JAVA_HOME=$HOME/.local/opt/jdk-17.0.20.1+1 $HOME/.local/opt/gradle-9.7.1/bin/gradle -p features/voice-capture/android --console=plain :core:test --tests 'lmf.voice.core.ModeMachineTest'`
Expected: compilation fails: `Unresolved reference 'ModeMachine'` (and `Input`, `Effect`).

- [ ] **Step 3: Write the implementation**

Create `features/voice-capture/android/core/src/main/kotlin/lmf/voice/core/ModeMachine.kt`:

```kotlin
package lmf.voice.core

/** Something that happened. Every input carries the time it happened. */
sealed interface Input {
    val atMs: Long

    /** The one-action toggle between Off and Passive (FR-002). */
    data class Toggle(override val atMs: Long) : Input

    /** The operator picks a mode directly. */
    data class Select(val mode: Mode, override val atMs: Long) : Input

    /** Periodic re-check of the guard against current conditions. */
    data class Tick(override val atMs: Long) : Input

    /** An external audio input appeared. */
    data class Attached(override val atMs: Long) : Input

    /** The external audio input went away. */
    data class Detached(override val atMs: Long) : Input

    /** The operator says what the attached input is, optionally starting Passive in the same action (FR-019). */
    data class Declare(val mic: MicType, val andPassive: Boolean, override val atMs: Long) : Input
}

/** What the platform layer must do, in list order. Order is part of the contract (FR-018). */
sealed interface Effect {
    data object StopCapture : Effect
    data object SealSegment : Effect
    data object RevokeIdentity : Effect
    data class StartCapture(val mode: Mode, val mic: MicType) : Effect
    data class Announce(val cause: OffCause) : Effect
    data object PromptDeclare : Effect
}

data class Transition(val state: ModeState, val effects: List<Effect>)

/**
 * The mode state machine: pure, no clocks, no Android. The platform feeds it inputs with the
 * current [Conditions] and performs the returned effects in order.
 */
object ModeMachine {
    private val NONE = emptyList<Effect>()

    /** After any restart the mode is Off until the operator sets it (FR-012). */
    fun boot(atMs: Long) = ModeState(Mode.OFF, SetBy.BOOT, OffCause.BOOT, MicType.OPEN, false, atMs)

    /**
     * Apply [input], then re-check the guard. Every step ends with that check, so no input can
     * leave a mode running that current conditions forbid; [Input.Tick] is the step with no
     * input, for when nothing else happens.
     */
    fun step(s: ModeState, input: Input, c: Conditions, cfg: Config): Transition {
        val t = when (input) {
            is Input.Toggle -> select(s, if (s.mode == Mode.OFF) Mode.PASSIVE else Mode.OFF, c, cfg, input.atMs)
            is Input.Select -> select(s, input.mode, c, cfg, input.atMs)
            is Input.Tick -> Transition(s, NONE)
            is Input.Attached -> attached(s, input.atMs)
            is Input.Detached -> detached(s, input.atMs)
            is Input.Declare -> declare(s, input, c, cfg)
        }
        return enforceGuard(t, c, cfg, input.atMs)
    }

    private fun select(s: ModeState, target: Mode, c: Conditions, cfg: Config, atMs: Long): Transition {
        if (target == s.mode) return Transition(s, NONE)
        if (target == Mode.OFF) {
            val off = s.copy(mode = Mode.OFF, setBy = SetBy.OPERATOR, cause = OffCause.OPERATOR, atMs = atMs)
            return Transition(off, listOf(Effect.StopCapture, Effect.SealSegment))
        }
        Guard.refusal(target, s.mic, c, cfg)?.let { return Transition(s, listOf(Effect.Announce(it))) }
        val running = s.copy(mode = target, setBy = SetBy.OPERATOR, cause = null, atMs = atMs)
        val start = Effect.StartCapture(target, s.mic)
        val effects = if (s.mode == Mode.OFF) listOf(start) else listOf(Effect.StopCapture, Effect.SealSegment, start)
        return Transition(running, effects)
    }

    /** The guard only lowers. Off is sticky: restored conditions never resume anything (FR-020). */
    private fun enforceGuard(t: Transition, c: Conditions, cfg: Config, atMs: Long): Transition {
        val s = t.state
        if (s.mode == Mode.OFF) return t
        val cause = Guard.refusal(s.mode, s.mic, c, cfg) ?: return t
        val off = s.copy(mode = Mode.OFF, setBy = SetBy.GUARD, cause = cause, atMs = atMs)
        return Transition(off, t.effects + listOf(Effect.StopCapture, Effect.SealSegment, Effect.Announce(cause)))
    }

    /**
     * FR-018, in order: stop capture, seal the segment, revoke the identity, go Off, announce.
     * Holds even at home, where the guard would allow Passive on the built-in mic.
     */
    private fun detached(s: ModeState, atMs: Long): Transition {
        if (!s.externalAttached) return Transition(s, NONE)
        val recording = s.mode != Mode.OFF
        val effects = buildList {
            if (recording) { add(Effect.StopCapture); add(Effect.SealSegment) }
            add(Effect.RevokeIdentity)
            if (recording) add(Effect.Announce(OffCause.MIC_DETACHED))
        }
        val next = s.copy(
            mode = Mode.OFF,
            setBy = if (recording) SetBy.GUARD else s.setBy,
            cause = if (recording) OffCause.MIC_DETACHED else s.cause,
            mic = MicType.OPEN,
            externalAttached = false,
            atMs = atMs,
        )
        return Transition(next, effects)
    }

    /**
     * A new input mid-recording would change the source under a segment already labelled with
     * the old mic, so it gets the same treatment as a detach, then a prompt to declare.
     */
    private fun attached(s: ModeState, atMs: Long): Transition {
        if (s.externalAttached) return Transition(s, NONE)
        val recording = s.mode != Mode.OFF
        val effects = buildList {
            if (recording) {
                add(Effect.StopCapture); add(Effect.SealSegment); add(Effect.Announce(OffCause.MIC_ATTACHED))
            }
            add(Effect.PromptDeclare)
        }
        val next = s.copy(
            mode = Mode.OFF,
            setBy = if (recording) SetBy.GUARD else s.setBy,
            cause = if (recording) OffCause.MIC_ATTACHED else s.cause,
            mic = MicType.UNKNOWN,
            externalAttached = true,
            atMs = atMs,
        )
        return Transition(next, effects)
    }

    /**
     * Identity is declared, never inferred (FR-017). Only an attached external input can be
     * declared, only while Off, and only as a known type.
     */
    private fun declare(s: ModeState, d: Input.Declare, c: Conditions, cfg: Config): Transition {
        if (!s.externalAttached || s.mode != Mode.OFF || d.mic == MicType.UNKNOWN) return Transition(s, NONE)
        val declared = s.copy(mic = d.mic, atMs = d.atMs)
        return if (d.andPassive) select(declared, Mode.PASSIVE, c, cfg, d.atMs) else Transition(declared, NONE)
    }
}
```

- [ ] **Step 4: Run the tests and make sure they pass**

Run: `JAVA_HOME=$HOME/.local/opt/jdk-17.0.20.1+1 $HOME/.local/opt/gradle-9.7.1/bin/gradle -p features/voice-capture/android --console=plain :core:test`
Expected: `BUILD SUCCESSFUL`; every test class so far passes.

- [ ] **Step 5: Commit**

```bash
git add features/voice-capture/android/core/src/main/kotlin/lmf/voice/core/ModeMachine.kt features/voice-capture/android/core/src/test/kotlin/lmf/voice/core/ModeMachineTest.kt
git commit -m "feat(voice-capture): mode state machine with guard, declaration and detach

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01YK4Hi3cmZm4ZLpE4ddGMTG"
```

---

### Task 4: Invariant checks over every input sequence

**Files:**
- Test: `features/voice-capture/android/core/src/test/kotlin/lmf/voice/core/ModeMachineInvariantTest.kt`

**Interfaces:**
- Consumes: everything from Tasks 1 and 3.
- Produces: nothing new. This task pins the safety properties with tests that don't depend on anyone having imagined the scenario: every three-step sequence over 11 inputs × 4 conditions × 4 configs, and 20,000 seeded random sequences of 30 steps.

The five properties: (1) only an operator action raises the mode; (2) a running mode is always one the guard permits under current conditions; (3) the effects leave capture running exactly when the mode says so, which is SC-003 at the model level; (4) a detach never restarts capture and never revokes before stopping; (5) with no external input attached, the mic is `OPEN`.

- [ ] **Step 1: Write the test**

Create `features/voice-capture/android/core/src/test/kotlin/lmf/voice/core/ModeMachineInvariantTest.kt`:

```kotlin
package lmf.voice.core

import kotlin.random.Random
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue
import kotlin.test.fail

/**
 * The safety properties, checked over every short input sequence and many long random ones,
 * rather than the scenarios someone thought to write down.
 */
class ModeMachineInvariantTest {
    private val conditions = listOf(true, false).flatMap { h -> listOf(true, false).map { Conditions(h, it) } }
    private val configs = listOf(Config(), Config(true, false), Config(false, true), Config(true, true))

    private fun inputs(at: Long): List<Input> = listOf(
        Input.Toggle(at),
        Input.Select(Mode.OFF, at), Input.Select(Mode.PASSIVE, at), Input.Select(Mode.ACTIVE, at),
        Input.Tick(at), Input.Attached(at), Input.Detached(at),
        Input.Declare(MicType.THROAT, true, at), Input.Declare(MicType.THROAT, false, at),
        Input.Declare(MicType.OPEN, true, at), Input.Declare(MicType.UNKNOWN, true, at),
    )

    private fun operatorRaise(prev: ModeState, i: Input) = when (i) {
        is Input.Toggle -> prev.mode == Mode.OFF
        is Input.Select -> i.mode != Mode.OFF
        is Input.Declare -> i.andPassive
        else -> false
    }

    /** Checks one step. [capturing] is the capture state implied by every effect so far. */
    private fun check(prev: ModeState, i: Input, c: Conditions, cfg: Config, capturing: Boolean): Pair<ModeState, Boolean> {
        val t = ModeMachine.step(prev, i, c, cfg)
        val next = t.state
        // 1. Nothing but an operator action raises the mode (FR-001).
        if (prev.mode == Mode.OFF && next.mode != Mode.OFF && !operatorRaise(prev, i)) fail("$i raised $prev to ${next.mode}")
        if (prev.mode != Mode.OFF && next.mode != Mode.OFF && next.mode != prev.mode && i !is Input.Select) {
            fail("$i changed ${prev.mode} to ${next.mode}")
        }
        // 2. A running mode is always one the guard permits right now.
        if (next.mode != Mode.OFF) assertNull(Guard.refusal(next.mode, next.mic, c, cfg), "running $next under $c $cfg")
        // 3. The effects leave capture running exactly when the mode says so (SC-003).
        var cap = capturing
        for (e in t.effects) when (e) {
            is Effect.StartCapture -> { assertTrue(!cap, "start while capturing"); cap = true; assertEquals(next.mic, e.mic) }
            Effect.StopCapture -> { assertTrue(cap, "stop while stopped"); cap = false }
            else -> {}
        }
        assertEquals(next.mode != Mode.OFF, cap, "mode ${next.mode} but capturing=$cap after $i")
        // 4. A detach never restarts capture, and revokes only after capture has stopped (FR-018).
        if (i is Input.Detached) {
            assertTrue(t.effects.none { it is Effect.StartCapture })
            val revoke = t.effects.indexOf(Effect.RevokeIdentity)
            val stop = t.effects.indexOf(Effect.StopCapture)
            if (stop >= 0 && revoke >= 0) assertTrue(stop < revoke, "revoke before stop: ${t.effects}")
        }
        // 5. The mic is UNKNOWN exactly when an external input is attached but undeclared.
        if (!next.externalAttached) assertEquals(MicType.OPEN, next.mic)
        return next to cap
    }

    @Test fun `every sequence of three steps`() {
        for (cfg in configs) {
            fun walk(s: ModeState, cap: Boolean, depth: Int) {
                if (depth == 3) return
                for (i in inputs(depth + 1L)) for (c in conditions) {
                    val (n, nc) = check(s, i, c, cfg, cap)
                    walk(n, nc, depth + 1)
                }
            }
            walk(ModeMachine.boot(0), false, 0)
        }
    }

    @Test fun `long random sequences`() {
        val rnd = Random(20260929)
        repeat(20_000) {
            val cfg = configs.random(rnd)
            var s = ModeMachine.boot(0)
            var cap = false
            for (step in 1..30) {
                val r = check(s, inputs(step.toLong()).random(rnd), conditions.random(rnd), cfg, cap)
                s = r.first; cap = r.second
            }
        }
    }
}
```

- [ ] **Step 2: Prove it can fail (mutation check)**

In `ModeMachine.step`, temporarily replace `return enforceGuard(t, c, cfg, input.atMs)` with `return t`.

Run: `JAVA_HOME=$HOME/.local/opt/jdk-17.0.20.1+1 $HOME/.local/opt/gradle-9.7.1/bin/gradle -p features/voice-capture/android --console=plain :core:test --tests 'lmf.voice.core.ModeMachineInvariantTest'`
Expected: FAIL (property 2: a running mode is not permitted).

Then **restore the line exactly**. A property test that can't fail is decoration, not verification.

- [ ] **Step 3: Run the full suite**

Run: `JAVA_HOME=$HOME/.local/opt/jdk-17.0.20.1+1 $HOME/.local/opt/gradle-9.7.1/bin/gradle -p features/voice-capture/android --console=plain :core:test`
Expected: `BUILD SUCCESSFUL`. The random test takes a few seconds.

- [ ] **Step 4: Commit**

```bash
git add features/voice-capture/android/core/src/test/kotlin/lmf/voice/core/ModeMachineInvariantTest.kt
git commit -m "test(voice-capture): safety invariants over all short and many random input sequences

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01YK4Hi3cmZm4ZLpE4ddGMTG"
```

---

### Task 5: The frame tee

**Files:**
- Create: `features/voice-capture/android/core/src/main/kotlin/lmf/voice/core/FrameTee.kt`
- Test: `features/voice-capture/android/core/src/test/kotlin/lmf/voice/core/FrameTeeTest.kt`

**Interfaces:**
- Consumes: nothing.
- Produces: `class FrameTee(writer: (ShortArray) -> Unit) { fun subscribe(capacity: Int): LossySubscriber; fun unsubscribe(sub); fun push(frame: ShortArray); fun close() }`; `class LossySubscriber { val dropped: Long; fun poll(): ShortArray? }`. Plan 4 passes the segment writer as `writer`; plan 6 subscribes the recognizer and runs its own drain loop on `poll()`. `push` runs on the capture thread. `close()` on every Off, so the privacy feed empties by construction.

- [ ] **Step 1: Write the failing test**

Create `features/voice-capture/android/core/src/test/kotlin/lmf/voice/core/FrameTeeTest.kt`:

```kotlin
package lmf.voice.core

import kotlin.test.Test
import kotlin.test.assertContentEquals
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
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
        assertFailsWith<IllegalStateException> { tee.push(frame(9)) }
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
```

- [ ] **Step 2: Run it to make sure it fails**

Run: `JAVA_HOME=$HOME/.local/opt/jdk-17.0.20.1+1 $HOME/.local/opt/gradle-9.7.1/bin/gradle -p features/voice-capture/android --console=plain :core:test --tests 'lmf.voice.core.FrameTeeTest'`
Expected: compilation fails: `Unresolved reference 'FrameTee'`.

- [ ] **Step 3: Write the implementation**

Create `features/voice-capture/android/core/src/main/kotlin/lmf/voice/core/FrameTee.kt`:

```kotlin
package lmf.voice.core

import java.util.concurrent.ArrayBlockingQueue
import java.util.concurrent.CopyOnWriteArrayList
import java.util.concurrent.atomic.AtomicLong

/**
 * One audio input, several consumers (FR-021). Android allows one capture client per input,
 * so the file writer and the live feed must share this.
 *
 * The writer is privileged: it runs on the capture thread and sees every frame, in order. If it
 * is slow, capture waits for it. Every other consumer gets a bounded queue and loses frames when
 * it falls behind, never slowing the writer.
 */
class FrameTee(private val writer: (ShortArray) -> Unit) {
    private val subscribers = CopyOnWriteArrayList<LossySubscriber>()
    @Volatile private var closed = false

    fun subscribe(capacity: Int): LossySubscriber {
        require(capacity > 0) { "capacity must be positive" }
        return LossySubscriber(capacity).also { subscribers += it }
    }

    fun unsubscribe(sub: LossySubscriber) {
        subscribers -= sub
        sub.clear()
    }

    /**
     * Copy for the subscribers first, then hand the original to the writer, so a writer that
     * reuses its buffer can't change what the live feed shows.
     */
    fun push(frame: ShortArray) {
        check(!closed) { "push after close" }
        val copy = if (subscribers.isEmpty()) null else frame.copyOf()
        writer(frame)
        if (copy != null) for (sub in subscribers) sub.offer(copy)
    }

    /**
     * Stop the stream. Subscribers are emptied, so nothing captured before Off can still be
     * displayed after it (SC-009): Off is provable by construction.
     */
    fun close() {
        closed = true
        for (sub in subscribers) sub.clear()
        subscribers.clear()
    }
}

class LossySubscriber internal constructor(capacity: Int) {
    private val queue = ArrayBlockingQueue<ShortArray>(capacity)
    private val droppedCount = AtomicLong()

    /** Frames this subscriber lost because it fell behind. */
    val dropped: Long get() = droppedCount.get()

    internal fun offer(frame: ShortArray) {
        if (!queue.offer(frame)) droppedCount.incrementAndGet()
    }

    internal fun clear() = queue.clear()

    /** The next frame, or null if none is waiting. Never blocks. */
    fun poll(): ShortArray? = queue.poll()
}
```

- [ ] **Step 4: Run the tests and make sure they pass**

Run: `JAVA_HOME=$HOME/.local/opt/jdk-17.0.20.1+1 $HOME/.local/opt/gradle-9.7.1/bin/gradle -p features/voice-capture/android --console=plain :core:test`
Expected: `BUILD SUCCESSFUL`; every test class so far passes.

- [ ] **Step 5: Commit**

```bash
git add features/voice-capture/android/core/src/main/kotlin/lmf/voice/core/FrameTee.kt features/voice-capture/android/core/src/test/kotlin/lmf/voice/core/FrameTeeTest.kt
git commit -m "feat(voice-capture): frame tee with a privileged writer and lossy subscribers

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01YK4Hi3cmZm4ZLpE4ddGMTG"
```

---

### Task 6: Record the plan's result

**Files:**
- Modify: `specs/004-voice-capture-stage0/spec.md` (status line only)

- [ ] **Step 1: Run the whole suite one final time from clean**

Run: `JAVA_HOME=$HOME/.local/opt/jdk-17.0.20.1+1 $HOME/.local/opt/gradle-9.7.1/bin/gradle -p features/voice-capture/android --console=plain clean :core:test`
Expected: `BUILD SUCCESSFUL`, 35 tests, 0 failures. Check the counts with:
`grep -h -o 'tests="[0-9]*" skipped="[0-9]*" failures="[0-9]*"' features/voice-capture/android/core/build/test-results/test/*.xml`

- [ ] **Step 2: Mark progress on the spec**

In `specs/004-voice-capture-stage0/spec.md`, change `**Status**: Draft` to `**Status**: Draft — plan 1 (pure core) implemented`.

- [ ] **Step 3: Commit**

```bash
git add specs/004-voice-capture-stage0/spec.md
git commit -m "docs(004): plan 1 (pure core) implemented

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01YK4Hi3cmZm4ZLpE4ddGMTG"
```
