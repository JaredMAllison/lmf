# Voice Capture Stage 0, Plan 3: The App Skeleton and SC-005 — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Put the core on the phone: a foreground service that owns the mode, a one-action toggle, the mode visible without unlocking, home probing that ignores VPN answers, liveness pings to the base, and the 8-hour Samsung measurement (SC-005).

**Architecture:** The Android layer stays thin. A new pure `AgentController` in the core turns platform events (toggle, tick, probe result) into mode-machine steps and hands the effects to an `EffectSink`. The Android `CaptureService` is that sink: a microphone-type foreground service with one agent thread for all controller calls, a network executor for probes and pings, and a capture thread that reads 20 ms frames into the `FrameTee`. Plan 3's writer only counts frames; plan 4 replaces it with the Opus segment writer.

**Tech Stack:** Kotlin 2.4.0, AGP 9.4.1, compileSdk/targetSdk 36, minSdk 31, the plain Android framework (no AndroidX; none is cached, and nothing here needs it).

**Spec:** `specs/004-voice-capture-stage0/spec.md`

**Built before writing:** the core additions pass 47 tests; the app builds a 2.8 MB debug APK, and `lintDebug` passes. Lint found one real defect, fixed here: the tile's "open the app" call exists only from API 34 while minSdk is 31. Review before writing found another: if the mic failed to open, the mode kept saying Passive (SC-003); a failed start now drops to Off. **Nothing here has run on a phone.** Tasks 4 and 5 are where the Android-specific claims become results.

## Scope

**In:** FR-001 to FR-003 on the phone, FR-009 (probe plus the VPN flag, `wearable-adr-010`), FR-010 and FR-012 on the phone, FR-013 (the phone's half: pings), FR-016 (Passive off until enabled in settings), SC-003, SC-004, SC-005.

**Out:** segment writing, sync and tiering (plan 4); attach/detach and declaration (plan 5; until then capture is pinned to the built-in mic); the live feed (plan 6); Active (plan 7, `activeEnabled` stays false here).

## Global Constraints

- "`compileSdk`/`targetSdk` 36, `minSdk` 31" (`wearable-adr-009` §2). Targeting current is what earns One UI's foreground-service guarantee.
- No AndroidX or other dependencies; the app depends only on `:core`.
- "After any restart, the mode MUST be Off until the operator sets it." (FR-012). No boot receiver, and the service returns `START_NOT_STICKY`.
- "At home" is a base answer over a non-VPN network (FR-009 as amended, `wearable-adr-010`). If a network's capabilities can't be read, treat it as a VPN (fail closed).
- The base token is never logged and never leaves the phone except in the `Authorization` header. App data is excluded from backup and device transfer.
- Monotonic time (`SystemClock.elapsedRealtime()`) for every controller call (`HomeTracker`'s contract).
- `local.properties` holds the SDK path and stays untracked (`.gitignore` already lists it).

## Review Focus

1. **The mic fails to open** (permission revoked, another app holding it). Expected: the mode drops to Off, with an alert. → Task 3, `startCapture` returns false. Verified on the device in Task 4, step 7.
2. **The network's capabilities can't be read.** Expected: treated as a VPN, so it isn't home. → Task 3, `BaseClient.probe`; Task 4, step 5 checks the VPN path on the device.
3. **The system kills the service.** Expected: it does not come back recording, and the tile says it isn't running. → Task 3, `START_NOT_STICKY`, `current = null` in `onDestroy`; Task 4, step 8.
4. **A plugged-in headset during plan 3.** Expected: capture stays on the built-in mic. → Task 3, `setPreferredDevice(TYPE_BUILTIN_MIC)`. It's a preference, not a guarantee, so Task 4, step 9 checks it on the device.
5. **Disabling Passive in settings while it is running.** Expected: Off on the next tick. → Task 1, `config is read at each step, so disabling passive takes effect on the next tick`.

---

### Task 1: The agent controller and display text (core)

**Files:**
- Create: `features/voice-capture/android/core/src/main/kotlin/lmf/voice/core/AgentController.kt`
- Create: `features/voice-capture/android/core/src/main/kotlin/lmf/voice/core/ModeDisplay.kt`
- Test: `features/voice-capture/android/core/src/test/kotlin/lmf/voice/core/AgentControllerTest.kt`
- Test: `features/voice-capture/android/core/src/test/kotlin/lmf/voice/core/ModeDisplayTest.kt`

**Interfaces:**
- Consumes: `ModeMachine`, `Input`, `Effect`, `HomeTracker.baseAnswered(atMs, viaVpn)`, `Config`, `Conditions` (plan 1).
- Produces: `interface EffectSink { fun perform(effect: Effect); fun stateChanged(state: ModeState, atHome: Boolean) }`; `class AgentController(config: () -> Config, home: HomeTracker, sink: EffectSink, nowMs: Long)` with `state`, `toggle(nowMs)`, `select(mode, nowMs)`, `tick(nowMs, storageOk)`, `probeResult(answered, viaVpn, atMs)`, `atHome(nowMs)`; `object ModeDisplay { fun title(s): String; fun detail(s, atHome): String }`. **Single-threaded by contract.**

- [ ] **Step 1: Write the failing tests**

Create `features/voice-capture/android/core/src/test/kotlin/lmf/voice/core/AgentControllerTest.kt`:

```kotlin
package lmf.voice.core

import kotlin.test.Test
import kotlin.test.assertEquals

class AgentControllerTest {
    private class Recorder : EffectSink {
        val effects = mutableListOf<Effect>()
        val shown = mutableListOf<Pair<Mode, Boolean>>()
        override fun perform(effect: Effect) { effects += effect }
        override fun stateChanged(state: ModeState, atHome: Boolean) { shown += state.mode to atHome }
    }

    private val on = Config(passiveEnabled = true)

    @Test fun `a new agent is off and nothing runs`() {
        // FR-012: the service starting is a restart; it never resumes a mode.
        val c = AgentController({ on }, HomeTracker(), Recorder(), 0)
        assertEquals(Mode.OFF, c.state.mode)
    }

    @Test fun `home comes only from a non-VPN answer`() {
        // wearable-adr-010, end to end through the controller.
        val r = Recorder()
        val c = AgentController({ on }, HomeTracker(), r, 0)
        c.probeResult(answered = true, viaVpn = true, atMs = 1_000)
        c.toggle(1_000)
        assertEquals(Mode.OFF, c.state.mode)
        assertEquals(listOf<Effect>(Effect.Refused(Mode.PASSIVE, OffCause.AWAY_FROM_HOME)), r.effects)
        c.probeResult(answered = true, viaVpn = false, atMs = 2_000)
        c.toggle(2_000)
        assertEquals(Mode.PASSIVE, c.state.mode)
    }

    @Test fun `losing the base forces off within the budget`() {
        // SC-004: probe every 10 s, tick every 5 s, stale after 45 s.
        val r = Recorder()
        val c = AgentController({ on }, HomeTracker(), r, 0)
        c.probeResult(true, false, 0)
        c.toggle(0)
        var t = 0L
        while (c.state.mode != Mode.OFF && t < 120_000) { t += 5_000; c.tick(t, storageOk = true) }
        assertEquals(Mode.OFF, c.state.mode)
        assertEquals(true, t <= 60_000, "forced off at $t ms")
    }

    @Test fun `every step reports the state for display`() {
        val r = Recorder()
        val c = AgentController({ on }, HomeTracker(), r, 0)
        c.probeResult(true, false, 0)
        c.toggle(0)
        c.toggle(1)
        assertEquals(listOf(Mode.PASSIVE to true, Mode.OFF to true), r.shown)
    }

    @Test fun `config is read at each step, so disabling passive takes effect on the next tick`() {
        var cfg = on
        val c = AgentController({ cfg }, HomeTracker(), Recorder(), 0)
        c.probeResult(true, false, 0)
        c.toggle(0)
        cfg = Config()
        c.tick(1, storageOk = true)
        assertEquals(Mode.OFF, c.state.mode)
        assertEquals(OffCause.DISABLED, c.state.cause)
    }
}
```

Create `features/voice-capture/android/core/src/test/kotlin/lmf/voice/core/ModeDisplayTest.kt`:

```kotlin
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
```

- [ ] **Step 2: Run them to make sure they fail**

Run: `JAVA_HOME=$HOME/.local/opt/jdk-17.0.20.1+1 ANDROID_HOME=$HOME/Android/sdk $HOME/.local/opt/gradle-9.7.1/bin/gradle -p features/voice-capture/android --console=plain :core:test --tests 'lmf.voice.core.AgentControllerTest' --tests 'lmf.voice.core.ModeDisplayTest'`
Expected: compilation fails, with `Unresolved reference 'AgentController'` and `'ModeDisplay'`.

- [ ] **Step 3: Write the implementation**

Create `features/voice-capture/android/core/src/main/kotlin/lmf/voice/core/AgentController.kt`:

```kotlin
package lmf.voice.core

/** Where the controller's effects go. The Android service implements this. */
interface EffectSink {
    fun perform(effect: Effect)

    /** Called after every step, so the notification and tile always show the current state. */
    fun stateChanged(state: ModeState, atHome: Boolean)
}

/**
 * Drives the mode machine from the platform's events. Pure: no clock, no threads, no Android.
 *
 * Not thread-safe by design. The service calls it from one thread only, and posts probe
 * results and button presses onto that thread.
 */
class AgentController(
    private val config: () -> Config,
    private val home: HomeTracker,
    private val sink: EffectSink,
    nowMs: Long,
) {
    var state: ModeState = ModeMachine.boot(nowMs)
        private set
    private var storageOk = true

    fun toggle(nowMs: Long) = apply(Input.Toggle(nowMs), nowMs)

    fun select(mode: Mode, nowMs: Long) = apply(Input.Select(mode, nowMs), nowMs)

    /** The periodic guard check. The service calls it every 5 s. */
    fun tick(nowMs: Long, storageOk: Boolean) {
        this.storageOk = storageOk
        apply(Input.Tick(nowMs), nowMs)
    }

    /** A probe of the base finished. Only an answer over a non-VPN network counts as home. */
    fun probeResult(answered: Boolean, viaVpn: Boolean, atMs: Long) {
        if (answered) home.baseAnswered(atMs, viaVpn)
    }

    fun atHome(nowMs: Long) = home.atHome(nowMs)

    private fun apply(input: Input, nowMs: Long) {
        val atHome = home.atHome(nowMs)
        val t = ModeMachine.step(state, input, Conditions(atHome, storageOk), config())
        state = t.state
        t.effects.forEach(sink::perform)
        sink.stateChanged(state, atHome)
    }
}
```

Create `features/voice-capture/android/core/src/main/kotlin/lmf/voice/core/ModeDisplay.kt`:

```kotlin
package lmf.voice.core

/** The words the notification and the tile show (FR-003). Pure, so it is tested. */
object ModeDisplay {
    fun title(s: ModeState): String = when (s.mode) {
        Mode.OFF -> "Voice: Off"
        Mode.PASSIVE -> "Voice: Passive, ${micName(s.mic)}"
        Mode.ACTIVE -> "Voice: Active, ${micName(s.mic)}"
    }

    fun detail(s: ModeState, atHome: Boolean): String {
        val place = if (atHome) "Home" else "Away"
        return if (s.mode == Mode.OFF) "${s.cause?.message ?: "Off."} ($place)" else "Recording. $place."
    }

    private fun micName(m: MicType) = when (m) {
        MicType.OPEN -> "open mic"
        MicType.THROAT -> "throat mic"
        MicType.UNKNOWN -> "undeclared mic"
    }
}
```

- [ ] **Step 4: Run the core suite**

Run: `JAVA_HOME=$HOME/.local/opt/jdk-17.0.20.1+1 ANDROID_HOME=$HOME/Android/sdk $HOME/.local/opt/gradle-9.7.1/bin/gradle -p features/voice-capture/android --console=plain :core:test --rerun`
Expected: `BUILD SUCCESSFUL`, 47 tests.

- [ ] **Step 5: Commit**

```bash
git add features/voice-capture/android/core/src/main/kotlin/lmf/voice/core/AgentController.kt features/voice-capture/android/core/src/main/kotlin/lmf/voice/core/ModeDisplay.kt features/voice-capture/android/core/src/test/kotlin/lmf/voice/core/AgentControllerTest.kt features/voice-capture/android/core/src/test/kotlin/lmf/voice/core/ModeDisplayTest.kt
git commit -m "feat(voice-capture): agent controller and mode display text in the core

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01YK4Hi3cmZm4ZLpE4ddGMTG"
```

---

### Task 2: The app module, settings and backup rules

**Files:**
- Modify: `features/voice-capture/android/settings.gradle.kts` (include `:app`)
- Modify: `features/voice-capture/android/build.gradle.kts` (declare the Android plugin)
- Create: `features/voice-capture/android/local.properties` (untracked)
- Create: `features/voice-capture/android/app/build.gradle.kts`
- Create: `features/voice-capture/android/app/src/main/AndroidManifest.xml`
- Create: `features/voice-capture/android/app/src/main/res/xml/data_extraction_rules.xml`
- Create: `features/voice-capture/android/app/src/main/kotlin/lmf/voice/app/Prefs.kt`
- Create: `features/voice-capture/android/app/src/main/kotlin/lmf/voice/app/SettingsActivity.kt`

**Interfaces:**
- Consumes: `Config` (plan 1).
- Produces: `class Prefs(context)` with `baseUrl`, `token`, `passiveEnabled`, `config()`. The manifest names `CaptureService`, `ModeTileService` and `ToggleActivity`, all written in Task 3. **This task's build therefore fails until Task 3**, so Task 2's gate is a compile of `Prefs`/`SettingsActivity` only (Step 3).

This task is configuration and UI, with no unit-testable logic. Its gate is the compiler and lint.

- [ ] **Step 1: Wire the module into the build**

In `features/voice-capture/android/settings.gradle.kts`, change `include(":core")` to `include(":core", ":app")`.

Replace `features/voice-capture/android/build.gradle.kts` with:

```kotlin
plugins {
    kotlin("jvm") version "2.4.0" apply false
    id("com.android.application") version "9.4.1" apply false
}
```

Create `features/voice-capture/android/local.properties` (untracked) with the one line: `sdk.dir=/home/operator/Android/sdk`

- [ ] **Step 2: Write the module files**

Create `features/voice-capture/android/app/build.gradle.kts`:

```kotlin
plugins {
    id("com.android.application")
}

android {
    namespace = "lmf.voice.app"
    compileSdk = 36

    defaultConfig {
        applicationId = "lmf.voice.app"
        minSdk = 31 // the floor for on-device recognition (wearable-adr-009)
        targetSdk = 36 // targeting current is what earns One UI's foreground-service guarantee
        versionCode = 1
        versionName = "0.3.0"
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
}

dependencies {
    implementation(project(":core"))
}
```

Create `features/voice-capture/android/app/src/main/AndroidManifest.xml`:

```xml
<?xml version="1.0" encoding="utf-8"?>
<manifest xmlns:android="http://schemas.android.com/apk/res/android">

    <uses-permission android:name="android.permission.RECORD_AUDIO" />
    <uses-permission android:name="android.permission.INTERNET" />
    <uses-permission android:name="android.permission.ACCESS_NETWORK_STATE" />
    <uses-permission android:name="android.permission.FOREGROUND_SERVICE" />
    <uses-permission android:name="android.permission.FOREGROUND_SERVICE_MICROPHONE" />
    <uses-permission android:name="android.permission.POST_NOTIFICATIONS" />
    <uses-permission android:name="android.permission.WAKE_LOCK" />
    <!-- Deliberately no RECEIVE_BOOT_COMPLETED: after a restart nothing runs until the operator starts it (FR-012). -->

    <application
        android:label="Voice capture"
        android:icon="@android:drawable/ic_btn_speak_now"
        android:allowBackup="false"
        android:dataExtractionRules="@xml/data_extraction_rules"
        android:usesCleartextTraffic="true">

        <activity
            android:name=".SettingsActivity"
            android:exported="true">
            <intent-filter>
                <action android:name="android.intent.action.MAIN" />
                <category android:name="android.intent.category.LAUNCHER" />
            </intent-filter>
        </activity>

        <!-- One action to toggle Off <-> Passive (FR-002). Bind the Samsung side key's double press to this. -->
        <activity
            android:name=".ToggleActivity"
            android:exported="true"
            android:label="Voice toggle"
            android:excludeFromRecents="true"
            android:noHistory="true"
            android:taskAffinity=""
            android:theme="@android:style/Theme.Translucent.NoTitleBar">
            <intent-filter>
                <action android:name="android.intent.action.MAIN" />
                <category android:name="android.intent.category.LAUNCHER" />
            </intent-filter>
        </activity>

        <service
            android:name=".CaptureService"
            android:exported="false"
            android:foregroundServiceType="microphone" />

        <service
            android:name=".ModeTileService"
            android:exported="true"
            android:icon="@android:drawable/ic_btn_speak_now"
            android:label="Voice"
            android:permission="android.permission.BIND_QUICK_SETTINGS_TILE">
            <intent-filter>
                <action android:name="android.service.quicksettings.action.QS_TILE" />
            </intent-filter>
            <meta-data android:name="android.service.quicksettings.ACTIVE_TILE" android:value="true" />
        </service>
    </application>
</manifest>
```

Create `features/voice-capture/android/app/src/main/res/xml/data_extraction_rules.xml`:

```xml
<?xml version="1.0" encoding="utf-8"?>
<!-- Private audio and the base token never leave the phone by backup or device transfer (FR-015). -->
<data-extraction-rules>
    <cloud-backup>
        <exclude domain="root" />
        <exclude domain="file" />
        <exclude domain="database" />
        <exclude domain="sharedpref" />
        <exclude domain="external" />
    </cloud-backup>
    <device-transfer>
        <exclude domain="root" />
        <exclude domain="file" />
        <exclude domain="database" />
        <exclude domain="sharedpref" />
        <exclude domain="external" />
    </device-transfer>
</data-extraction-rules>
```

Create `features/voice-capture/android/app/src/main/kotlin/lmf/voice/app/Prefs.kt`:

```kotlin
package lmf.voice.app

import android.content.Context
import lmf.voice.core.Config

/** Instance configuration on the phone. Everything is off until the operator turns it on (FR-016). */
class Prefs(context: Context) {
    private val p = context.getSharedPreferences("voice", Context.MODE_PRIVATE)

    var baseUrl: String
        get() = p.getString("base_url", "") ?: ""
        set(v) = p.edit().putString("base_url", v.trim().trimEnd('/')).apply()

    var token: String
        get() = p.getString("token", "") ?: ""
        set(v) = p.edit().putString("token", v.trim()).apply()

    var passiveEnabled: Boolean
        get() = p.getBoolean("passive_enabled", false)
        set(v) = p.edit().putBoolean("passive_enabled", v).apply()

    fun config() = Config(passiveEnabled = passiveEnabled, activeEnabled = false)
}
```

Create `features/voice-capture/android/app/src/main/kotlin/lmf/voice/app/SettingsActivity.kt`:

```kotlin
package lmf.voice.app

import android.Manifest
import android.app.Activity
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import android.os.Bundle
import android.text.InputType
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.Switch
import android.widget.TextView

/** Configuration and start/stop. Built in code: no layouts, no AndroidX. */
class SettingsActivity : Activity() {
    private lateinit var prefs: Prefs

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        prefs = Prefs(this)
        val url = EditText(this).apply { hint = "Base URL, e.g. http://192.0.2.8:7840"; setText(prefs.baseUrl) }
        val token = EditText(this).apply {
            hint = "Base token"
            setText(prefs.token)
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD
        }
        val passive = Switch(this).apply { text = "Passive enabled (consent obtained)"; isChecked = prefs.passiveEnabled }
        val status = TextView(this)
        val save = Button(this).apply {
            text = "Save"
            setOnClickListener {
                prefs.baseUrl = url.text.toString()
                prefs.token = token.text.toString()
                prefs.passiveEnabled = passive.isChecked
                status.text = "Saved."
            }
        }
        val start = Button(this).apply {
            text = "Start agent"
            setOnClickListener { startAgent(status) }
        }
        val stop = Button(this).apply {
            text = "Stop agent"
            setOnClickListener { CaptureService.send(this@SettingsActivity, CaptureService.ACTION_STOP) }
        }
        setContentView(LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(48, 96, 48, 48)
            listOf(url, token, passive, save, start, stop, status).forEach(::addView)
        })
    }

    private fun startAgent(status: TextView) {
        val wanted = buildList {
            add(Manifest.permission.RECORD_AUDIO)
            if (Build.VERSION.SDK_INT >= 33) add(Manifest.permission.POST_NOTIFICATIONS)
        }
        val needed = wanted.filter { checkSelfPermission(it) != PackageManager.PERMISSION_GRANTED }
        if (needed.isNotEmpty()) {
            requestPermissions(needed.toTypedArray(), 1)
            status.text = "Grant the permissions, then press Start again."
            return
        }
        // Started from the foreground, as Android requires for a microphone service.
        startForegroundService(Intent(this, CaptureService::class.java).setAction(CaptureService.ACTION_START))
        status.text = "Agent started. It is Off until you toggle it."
    }
}
```

- [ ] **Step 3: Compile what exists**

Run: `JAVA_HOME=$HOME/.local/opt/jdk-17.0.20.1+1 ANDROID_HOME=$HOME/Android/sdk $HOME/.local/opt/gradle-9.7.1/bin/gradle -p features/voice-capture/android --console=plain :app:compileDebugKotlin`
Expected: `BUILD SUCCESSFUL` (Kotlin compiles; the manifest's missing classes only fail at `assembleDebug`, which Task 3 runs).

- [ ] **Step 4: Commit**

```bash
git add features/voice-capture/android/settings.gradle.kts features/voice-capture/android/build.gradle.kts features/voice-capture/android/app/build.gradle.kts features/voice-capture/android/app/src/main/AndroidManifest.xml features/voice-capture/android/app/src/main/res/xml/data_extraction_rules.xml features/voice-capture/android/app/src/main/kotlin/lmf/voice/app/Prefs.kt features/voice-capture/android/app/src/main/kotlin/lmf/voice/app/SettingsActivity.kt
git status --short features/voice-capture/android/local.properties   # expect nothing: it is ignored
git commit -m "feat(voice-capture): app module, settings, and backup exclusion

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01YK4Hi3cmZm4ZLpE4ddGMTG"
```

---

### Task 3: The service, tile, toggle and base client

**Files:**
- Create: `features/voice-capture/android/app/src/main/kotlin/lmf/voice/app/BaseClient.kt`
- Create: `features/voice-capture/android/app/src/main/kotlin/lmf/voice/app/CaptureService.kt`
- Create: `features/voice-capture/android/app/src/main/kotlin/lmf/voice/app/ModeTileService.kt`
- Create: `features/voice-capture/android/app/src/main/kotlin/lmf/voice/app/ToggleActivity.kt`

**Interfaces:**
- Consumes: `AgentController`, `EffectSink`, `ModeDisplay` (Task 1); `Prefs` (Task 2); `FrameTee`, `HomeTracker`, `Effect`, `Mode`, `ModeState` (plan 1); the base's `GET /health` and `POST /liveness` (plan 2).
- Produces: `CaptureService` actions `ACTION_START`, `ACTION_TOGGLE` and `ACTION_STOP`; `CaptureService.current: ModeState?` for the tile; a frame-counting writer on the tee, which plan 4 replaces.

- [ ] **Step 1: Write the four files**

Create `features/voice-capture/android/app/src/main/kotlin/lmf/voice/app/BaseClient.kt`:

```kotlin
package lmf.voice.app

import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import java.net.HttpURLConnection
import java.net.URL

/** Talks to the base. Blocking; call from a worker thread. */
class BaseClient(private val connectivity: ConnectivityManager, private val baseUrl: () -> String, private val token: () -> String) {

    data class Probe(val answered: Boolean, val viaVpn: Boolean)

    /**
     * GET /health on the network that is active right now, and report whether that network is a
     * VPN. The probe is bound to that network so the answer and the VPN flag describe the same
     * route (wearable-adr-010).
     */
    fun probe(): Probe {
        val network = connectivity.activeNetwork ?: return Probe(false, false)
        val viaVpn = connectivity.getNetworkCapabilities(network)?.hasTransport(NetworkCapabilities.TRANSPORT_VPN) ?: true
        val base = baseUrl().ifEmpty { return Probe(false, viaVpn) }
        return try {
            val conn = network.openConnection(URL("$base/health")) as HttpURLConnection
            conn.connectTimeout = 3_000
            conn.readTimeout = 3_000
            val ok = conn.responseCode == 200 && conn.inputStream.bufferedReader().readText().contains("\"ok\"")
            conn.disconnect()
            Probe(ok, viaVpn)
        } catch (e: Exception) {
            Probe(false, viaVpn)
        }
    }

    /** POST /liveness. Returns whether the base recorded it. */
    fun liveness(mode: String): Boolean {
        val base = baseUrl().ifEmpty { return false }
        return try {
            val conn = URL("$base/liveness").openConnection() as HttpURLConnection
            conn.requestMethod = "POST"
            conn.connectTimeout = 3_000
            conn.readTimeout = 3_000
            conn.doOutput = true
            conn.setRequestProperty("Authorization", "Bearer ${token()}")
            conn.setRequestProperty("Content-Type", "application/json")
            conn.outputStream.use { it.write("""{"agent": "phone", "mode": "$mode"}""".toByteArray()) }
            val ok = conn.responseCode == 200
            conn.disconnect()
            ok
        } catch (e: Exception) {
            false
        }
    }
}
```

Create `features/voice-capture/android/app/src/main/kotlin/lmf/voice/app/CaptureService.kt`:

```kotlin
package lmf.voice.app

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.media.AudioDeviceInfo
import android.media.AudioFormat
import android.media.AudioManager
import android.media.AudioRecord
import android.media.MediaRecorder
import android.net.ConnectivityManager
import android.os.Handler
import android.os.HandlerThread
import android.os.IBinder
import android.os.PowerManager
import android.os.SystemClock
import android.service.quicksettings.TileService
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicLong
import lmf.voice.core.AgentController
import lmf.voice.core.Effect
import lmf.voice.core.EffectSink
import lmf.voice.core.FrameTee
import lmf.voice.core.HomeTracker
import lmf.voice.core.Mode
import lmf.voice.core.ModeDisplay
import lmf.voice.core.ModeState

/**
 * The capture agent. A microphone-type foreground service that owns the mode machine on one
 * thread. It runs while Off too, so liveness and the mode display keep working, but it only
 * opens the mic while a mode is recording.
 */
class CaptureService : Service(), EffectSink {

    companion object {
        const val ACTION_START = "lmf.voice.START"
        const val ACTION_TOGGLE = "lmf.voice.TOGGLE"
        const val ACTION_STOP = "lmf.voice.STOP"
        private const val NOTE_ONGOING = 1
        private const val NOTE_ALERT = 2
        private const val TICK_MS = 5_000L
        private const val PROBE_MS = 10_000L
        private const val LIVENESS_MS = 60_000L
        private const val SAMPLE_RATE = 16_000
        private const val FRAME_SAMPLES = 320 // 20 ms
        private const val MIN_FREE_BYTES = 200L * 1024 * 1024
        private const val WAKE_LEASE_MS = 10 * 60_000L

        /** What the tile shows. Written on the agent thread, read by the tile. */
        @Volatile var current: ModeState? = null
            private set

        fun send(context: Context, action: String) {
            context.startService(Intent(context, CaptureService::class.java).setAction(action))
        }
    }

    private lateinit var thread: HandlerThread
    private lateinit var agent: Handler
    private val net = Executors.newSingleThreadExecutor()
    private lateinit var controller: AgentController
    private lateinit var prefs: Prefs
    private lateinit var client: BaseClient
    private lateinit var wakeLock: PowerManager.WakeLock
    private var tee: FrameTee? = null
    private var captureThread: Thread? = null
    private val framesWritten = AtomicLong()

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        prefs = Prefs(this)
        client = BaseClient(getSystemService(ConnectivityManager::class.java), { prefs.baseUrl }, { prefs.token })
        wakeLock = getSystemService(PowerManager::class.java)
            .newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "lmf.voice:capture")
            .apply { setReferenceCounted(false) }
        val nm = getSystemService(NotificationManager::class.java)
        nm.createNotificationChannel(NotificationChannel("mode", "Recording mode", NotificationManager.IMPORTANCE_LOW))
        nm.createNotificationChannel(NotificationChannel("alerts", "Mode changes", NotificationManager.IMPORTANCE_HIGH))
        thread = HandlerThread("voice-agent").also { it.start() }
        agent = Handler(thread.looper)
        agent.post { controller = AgentController({ prefs.config() }, HomeTracker(), this, now()) }
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        when (intent?.action) {
            ACTION_START -> {
                startForeground(NOTE_ONGOING, ongoing("Voice: Off", "Starting."),
                    ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE)
                agent.post { controller.let { stateChanged(it.state, it.atHome(now())) } }
                agent.post(tickLoop)
                agent.post(probeLoop)
                agent.post(livenessLoop)
            }
            ACTION_TOGGLE -> agent.post { controller.toggle(now()) }
            ACTION_STOP -> agent.post {
                if (controller.state.mode != Mode.OFF) controller.select(Mode.OFF, now())
                stopForeground(STOP_FOREGROUND_REMOVE)
                stopSelf()
            }
        }
        // Not STICKY: if the system kills the agent it must not come back recording (FR-012).
        return START_NOT_STICKY
    }

    override fun onDestroy() {
        agent.removeCallbacksAndMessages(null)
        stopCapture()
        if (wakeLock.isHeld) wakeLock.release()
        current = null
        TileService.requestListeningState(this, android.content.ComponentName(this, ModeTileService::class.java))
        thread.quitSafely()
        net.shutdownNow()
        super.onDestroy()
    }

    private fun now() = SystemClock.elapsedRealtime() // monotonic, per HomeTracker's contract

    private val tickLoop = object : Runnable {
        override fun run() {
            controller.tick(now(), storageOk = filesDir.usableSpace > MIN_FREE_BYTES)
            // While recording, keep the CPU awake on a renewed lease rather than an open-ended
            // hold, so a crash can't pin it awake forever.
            if (controller.state.mode != Mode.OFF) wakeLock.acquire(WAKE_LEASE_MS)
            agent.postDelayed(this, TICK_MS)
        }
    }

    private val probeLoop = object : Runnable {
        override fun run() {
            net.execute {
                val p = client.probe()
                val at = now()
                agent.post { controller.probeResult(p.answered, p.viaVpn, at) }
            }
            agent.postDelayed(this, PROBE_MS)
        }
    }

    private val livenessLoop = object : Runnable {
        override fun run() {
            val mode = controller.state.mode.name.lowercase()
            net.execute { client.liveness(mode) }
            agent.postDelayed(this, LIVENESS_MS)
        }
    }

    // --- EffectSink: runs on the agent thread -------------------------------------------------

    override fun perform(effect: Effect) {
        when (effect) {
            // If the mic can't open, the mode must not keep claiming to record (SC-003). Posted,
            // not called, because we are inside the controller's effect loop.
            is Effect.StartCapture -> if (!startCapture()) agent.post { controller.select(Mode.OFF, now()) }
            Effect.StopCapture -> stopCapture()
            Effect.SealSegment -> {} // plan 4: the segment writer
            Effect.RevokeIdentity, Effect.PromptDeclare -> {} // plan 5: device watch
            is Effect.Announce -> alert(effect.cause.message)
            is Effect.Refused -> alert(effect.message)
        }
    }

    override fun stateChanged(state: ModeState, atHome: Boolean) {
        current = state
        val nm = getSystemService(NotificationManager::class.java)
        nm.notify(NOTE_ONGOING, ongoing(ModeDisplay.title(state), ModeDisplay.detail(state, atHome)))
        TileService.requestListeningState(this, android.content.ComponentName(this, ModeTileService::class.java))
    }

    // --- Capture --------------------------------------------------------------------------------

    /** Open the mic and start the capture thread. False if the mic could not be opened. */
    private fun startCapture(): Boolean {
        val t = FrameTee { framesWritten.incrementAndGet() } // plan 4 replaces this with the Opus segment writer
        val minBuf = AudioRecord.getMinBufferSize(SAMPLE_RATE, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT)
        val record = try {
            AudioRecord(MediaRecorder.AudioSource.MIC, SAMPLE_RATE, AudioFormat.CHANNEL_IN_MONO,
                AudioFormat.ENCODING_PCM_16BIT, maxOf(minBuf, FRAME_SAMPLES * 2 * 10))
        } catch (e: SecurityException) {
            alert("Can't record: the microphone permission is missing. Recording is Off.")
            return false
        }
        if (record.state != AudioRecord.STATE_INITIALIZED) {
            record.release()
            alert("Can't record: the microphone is unavailable. Recording is Off.")
            return false
        }
        // Until plan 5 can see an external mic come and go, capture only from the built-in mic,
        // so a plugged-in device can never be recorded under the wrong identity (FR-018).
        getSystemService(AudioManager::class.java).getDevices(AudioManager.GET_DEVICES_INPUTS)
            .firstOrNull { it.type == AudioDeviceInfo.TYPE_BUILTIN_MIC }
            ?.let { record.setPreferredDevice(it) }
        tee = t
        wakeLock.acquire(WAKE_LEASE_MS)
        captureThread = Thread({
            record.startRecording()
            val frame = ShortArray(FRAME_SAMPLES)
            while (!Thread.currentThread().isInterrupted) {
                val n = record.read(frame, 0, FRAME_SAMPLES)
                if (n > 0) t.push(frame.copyOf(n))
            }
            record.stop()
            record.release()
        }, "voice-capture").also { it.start() }
        return true
    }

    private fun stopCapture() {
        tee?.close()
        tee = null
        captureThread?.interrupt()
        captureThread?.join(1_000)
        captureThread = null
        if (wakeLock.isHeld) wakeLock.release()
    }

    // --- Notifications ----------------------------------------------------------------------------

    private fun ongoing(title: String, text: String): Notification {
        val toggle = PendingIntent.getService(this, 0,
            Intent(this, CaptureService::class.java).setAction(ACTION_TOGGLE), PendingIntent.FLAG_IMMUTABLE)
        val open = PendingIntent.getActivity(this, 0,
            Intent(this, SettingsActivity::class.java), PendingIntent.FLAG_IMMUTABLE)
        return Notification.Builder(this, "mode")
            .setSmallIcon(android.R.drawable.ic_btn_speak_now)
            .setContentTitle(title)
            .setContentText(text)
            .setOngoing(true)
            .setVisibility(Notification.VISIBILITY_PUBLIC) // visible on the lock screen (FR-003)
            .setContentIntent(open)
            .addAction(Notification.Action.Builder(null, "Toggle", toggle).build())
            .build()
    }

    private fun alert(text: String) {
        getSystemService(NotificationManager::class.java).notify(NOTE_ALERT,
            Notification.Builder(this, "alerts")
                .setSmallIcon(android.R.drawable.ic_dialog_alert)
                .setContentTitle("Voice")
                .setContentText(text)
                .setVisibility(Notification.VISIBILITY_PUBLIC)
                .setAutoCancel(true)
                .build())
    }
}
```

Create `features/voice-capture/android/app/src/main/kotlin/lmf/voice/app/ModeTileService.kt`:

```kotlin
package lmf.voice.app

import android.annotation.SuppressLint
import android.app.PendingIntent
import android.content.Intent
import android.os.Build
import android.service.quicksettings.Tile
import android.service.quicksettings.TileService
import lmf.voice.core.Mode
import lmf.voice.core.ModeDisplay

/** Quick-settings tile: one tap toggles Off <-> Passive (FR-002), and it shows the mode (FR-003). */
class ModeTileService : TileService() {
    override fun onStartListening() = refresh()

    // Below API 34 the Intent overload is the only way to open the app from a tile, and
    // wearable-adr-009 keeps minSdk 31. The PendingIntent overload is used wherever it exists.
    @SuppressLint("StartActivityAndCollapseDeprecated")
    override fun onClick() {
        if (CaptureService.current == null) {
            // Not running: open the app to start it. A microphone service can't start from here.
            val intent = Intent(this, SettingsActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            if (Build.VERSION.SDK_INT >= 34) {
                startActivityAndCollapse(PendingIntent.getActivity(this, 0, intent, PendingIntent.FLAG_IMMUTABLE))
            } else {
                @Suppress("DEPRECATION")
                startActivityAndCollapse(intent)
            }
            return
        }
        CaptureService.send(this, CaptureService.ACTION_TOGGLE)
    }

    private fun refresh() {
        val tile = qsTile ?: return
        val s = CaptureService.current
        tile.state = when {
            s == null -> Tile.STATE_UNAVAILABLE
            s.mode == Mode.OFF -> Tile.STATE_INACTIVE
            else -> Tile.STATE_ACTIVE
        }
        tile.label = if (s == null) "Voice: not running" else ModeDisplay.title(s)
        tile.updateTile()
    }
}
```

Create `features/voice-capture/android/app/src/main/kotlin/lmf/voice/app/ToggleActivity.kt`:

```kotlin
package lmf.voice.app

import android.app.Activity
import android.content.Intent
import android.os.Bundle

/** No screen: one launch = one toggle. Bind the Samsung side key's double press to this (FR-002). */
class ToggleActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (CaptureService.current == null) {
            startActivity(Intent(this, SettingsActivity::class.java))
        } else {
            CaptureService.send(this, CaptureService.ACTION_TOGGLE)
        }
        finish()
    }
}
```

- [ ] **Step 2: Build and lint**

Run: `JAVA_HOME=$HOME/.local/opt/jdk-17.0.20.1+1 ANDROID_HOME=$HOME/Android/sdk $HOME/.local/opt/gradle-9.7.1/bin/gradle -p features/voice-capture/android --console=plain :app:lintDebug :app:assembleDebug`
Expected: `BUILD SUCCESSFUL`; `app/build/outputs/apk/debug/app-debug.apk` about 2.8 MB. The lint report shows no errors. The warnings are `SetTextI18n` (untranslated strings), `OldTargetApi`, `GradleDependency` and `UsableSpace`, all accepted for Stage 0.

- [ ] **Step 3: Run the core suite, unchanged**

Run: `JAVA_HOME=$HOME/.local/opt/jdk-17.0.20.1+1 ANDROID_HOME=$HOME/Android/sdk $HOME/.local/opt/gradle-9.7.1/bin/gradle -p features/voice-capture/android --console=plain :core:test --rerun`
Expected: 47 tests, 0 failures.

- [ ] **Step 4: Commit**

```bash
git add features/voice-capture/android/app/src/main/kotlin/lmf/voice/app/BaseClient.kt features/voice-capture/android/app/src/main/kotlin/lmf/voice/app/CaptureService.kt features/voice-capture/android/app/src/main/kotlin/lmf/voice/app/ModeTileService.kt features/voice-capture/android/app/src/main/kotlin/lmf/voice/app/ToggleActivity.kt
git commit -m "feat(voice-capture): capture service, quick-settings tile, side-key toggle, base client

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01YK4Hi3cmZm4ZLpE4ddGMTG"
```

---

### Task 4: On the A16 — install and verify (operator present)

This is the first time any of this runs on a phone. **Each step needs the operator's hands, and every result is recorded in `Hardware/wearable-rig.md` in the Marlin vault, witnessed or not.**

- [ ] **Step 1: Connect.** On the A16: Settings → Developer options → Wireless debugging → Pair device with pairing code. On Gretchen: `~/Android/sdk/platform-tools/adb pair <ip>:<pair-port>` (enter the code), then `adb connect <ip>:<port>`. Expected: `adb devices` lists the phone.
- [ ] **Step 2: Install.** `adb install -r features/voice-capture/android/app/build/outputs/apk/debug/app-debug.apk`. Expected: `Success`.
- [ ] **Step 3: Configure.** Open **Voice capture**. Base URL `http://192.0.2.8:7840`; token from `~/.config/voice-base/token` (paste it by hand; don't pass it through chat); **Passive enabled** only after household consent (`wearable-adr-008` §7). Save, then Start agent and grant both permissions. Expected: a "Voice: Off" notification, visible on the lock screen (FR-003).
- [ ] **Step 4: Toggle.** Add the **Voice** tile to quick settings; tap it. Expected: "Voice: Passive, open mic" within 2 s, the green mic indicator on; tap again, and it's Off, with the indicator gone (US2, SC-003).
- [ ] **Step 5: Home vs. VPN.** On home Wi-Fi with WireGuard **off**, Passive is allowed. Turn WireGuard **on** and wait up to 60 s. Expected: Off, with the away reason (`wearable-adr-010`); toggling On is refused. Turn WireGuard off: it stays Off (sticky, FR-020).
- [ ] **Step 6: Side key.** Settings → Advanced features → Side button → Double press → Open app → **Voice toggle**. Expected: a double press toggles (FR-002). If One UI won't list it, record that; the tile is the fallback.
- [ ] **Step 7: The mic fails.** Revoke the microphone permission in app settings, then toggle On. Expected: an alert, and the mode shows Off (Review Focus 1).
- [ ] **Step 8: Killed.** In Passive, `adb shell am kill lmf.voice.app` (or swipe the app away). Expected: the notification disappears, the mic indicator turns off, and the tile shows "Voice: not running"; nothing restarts by itself (FR-012).
- [ ] **Step 9: A headset during plan 3.** Plug in the throat-mic chain, toggle Passive, speak into the room. Expected: the mic indicator shows recording from the phone mic (pinned to the built-in mic). Record what actually happens: `setPreferredDevice` is advisory.
- [ ] **Step 10: Liveness.** On Gretchen: `T=$(cat ~/.config/voice-base/token); curl -s -H "Authorization: Bearer $T" "http://192.0.2.8:7840/liveness/gaps?since_ms=$(( $(date +%s%3N) - 600000 ))"`. Expected: `"gaps": []` while the agent runs.

---

### Task 5: SC-005 — eight hours on the A16

"The capture agent runs 8 hours on the A16, including idle, with no liveness gap over 5 minutes. **A fail is also a valid result.**" (SC-005)

- [ ] **Step 1:** At home, WireGuard off, Passive on, the screen off; ordinary use of the phone is allowed. Note the start time.
- [ ] **Step 2:** After at least 8 hours, on Gretchen: `curl -s -H "Authorization: Bearer $T" "http://192.0.2.8:7840/liveness/gaps?since_ms=<start epoch ms>&threshold_ms=300000"`.
- [ ] **Step 3:** Record the gaps, the battery used (Settings → Battery), and whether the agent was ever stopped, in `Hardware/wearable-rig.md` and in the project's check-ins. **A gap is a result, not a bug to hide:** it moves the dedicated-phone decision earlier (`wearable-adr-009`, S23 vs. Pixel).

---

### Task 6: README and spec status

- [ ] **Step 1:** In `features/voice-capture/README.md`, replace the `android/app/` row with: `` | `android/app/` | The Android capture agent: foreground service, quick-settings tile, side-key toggle, home probe, liveness | The phone | ``, and add under **Build and test**: `` JAVA_HOME=$HOME/.local/opt/jdk-17.0.20.1+1 ANDROID_HOME=$HOME/Android/sdk $HOME/.local/opt/gradle-9.7.1/bin/gradle -p features/voice-capture/android --console=plain :app:assembleDebug ``.
- [ ] **Step 2:** In `specs/004-voice-capture-stage0/spec.md`, set `**Status**: Draft — plans 1 (pure core), 2 (base) and 3 (app skeleton) implemented`, adding `; SC-005: <result>` once Task 5 has one.
- [ ] **Step 3: Commit**

```bash
git add features/voice-capture/README.md specs/004-voice-capture-stage0/spec.md
git commit -m "docs(004): plan 3 (app skeleton) implemented

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Claude-Session: https://claude.ai/code/session_01YK4Hi3cmZm4ZLpE4ddGMTG"
```
