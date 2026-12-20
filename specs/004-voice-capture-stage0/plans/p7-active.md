# Plan 7 — Active: push-to-talk commands

**Build step:** B7 (see `p1-core.md`). **Spec:** US6, FR-014, FR-028–FR-032; amends FR-001 and FR-031 (below).
**Depends on:** plans 1–5 (built). Plan 6 (live feed) is **not** a prerequisite: Active needs only the on-device recognizer, which already exists for the day map's "elaborate" window (`ElaborateWindow.kt`).
**Status:** draft, 2026-10-09. T0 done (press, then speak); O1, O2 and O3 decided. **Signed off by the operator 2026-10-10** (*"Looks good."*).

## Operator decision this plan rests on

**Active is not a standing mode. Active is what push-to-talk does.** Operator, 2026-10-09: *"Lets proceed as intended. PTT mode = Active."* The standing modes become **Off and Passive**; a PTT press is an **Active utterance** in either. This answers the open question "what Active means as a standing mode, when PTT already works in every mode" (commands note) and amends:

- **FR-001** — "three modes (Off, Passive, Active)" → two standing modes (Off, Passive) chosen only by the operator, plus Active utterances started only by the trigger.
- **`wearable-adr-008`** §1 (three declared modes) — same amendment; the ADR is `proposed`, so it is amended in place with a dated note.
- `Mode.ACTIVE` stays in the core as a **segment label** (`mode: active` on utterance segments) but can no longer be selected (`Select(ACTIVE)` is refused). `Config.activeEnabled` stays as the per-instance switch for PTT (FR-016).

## ⚠️ Hardware finding that may amend FR-031

FR-031 says the trigger opens the input **"for the duration of the hold"**. On this kit the PTT button is a **mute**: held = mic grounded (bench 2026-09-26; `Hardware/wearable-rig.md`). Holding it to talk would record silence. On the harness phone the button reaches Android as a **media button** (operator, 2026-10-09). So the trigger semantics are decided by **T0**, a measurement, before any trigger code:

- **If** Android reports press and release as separate key events and the mic is live after release → **press-release starts an utterance; speech ends it** (a second press, or a silence timeout). FR-031 amended to "from the trigger until the utterance ends".
- **If** the mic carries speech while held (the mute does not ground on the harness phone's jack) → keep FR-031 as written (hold to talk).

## T0 result (2026-10-09, harness phone, witnessed)

**Holding the button grounds the mic: hold-to-talk records digital silence.** Two holds during Passive on the throat mic (recording `20261010T033927Z-86da10ad`):

| Hold (Android key events, keycode 79) | Audio |
|---|---|
| down 20:39:37.065 → up 40.427 (offset 9.73–13.10 s) | −101.5 dBFS from 9.25 to 13.4 s |
| down 20:39:44.075 → up 46.780 (offset 16.74–19.45 s) | −101.5 dBFS from 16.25 to 19.6 s |

Voice at −17 to −35 dBFS either side; the transcript skips both spans. Down and up arrive as **separate events**, also **with the screen locked**. The mic goes silent **~0.5 s before** the key-down event (contact first, then Android's debounce). A quick press reports down and up 5–7 ms apart.

**Consequence: FR-031 is amended to "a press (down and up) starts an utterance; the utterance ends per O2".** The input opens after the release, never during the hold. O2 is now live.

## Scope

**In:**
1. **T0 — trigger measurement** on the harness phone: key events (down/up, keycode, repeat) and the mic signal while held and after release. Recorded in the vault.
2. **Core: utterance session** (pure). States Idle → Listening → Recognizing → Responding → Idle, driven by trigger events, recognizer results, a silence/length timeout and barge-in (FR-032). Opens the input only for the utterance when the mode is Off (FR-031), marks the utterance segment declared, never changes the standing mode.
3. **Core: verb parser** (pure). The fixed set from the commands note (operator, 2026-09-30): `capture <text>`, `status`, `time`, `map`, `task` ("what's next"), `mode passive` / `mode off`, `query <text>`. **Unmatched → inbox, verbatim, linked to its audio** (FR-028); never refused or executed speculatively. No verb deletes or overwrites (FR-029). `mode passive` goes through the guard like any Select.
4. **Core: consent for Active** — none: PTT is always allowed (O1, decided). The guard's consent check stays Passive-only; T3 adds a test pinning that.
5. **App: trigger interface** (FR-014) with two implementations: the headset media button (a `MediaSession` held while the service runs) and the existing notification/quick-settings control as the soft trigger.
6. **App: utterance capture** from the single input (FR-021): when Passive is running, the utterance is a span of the live stream (tee subscriber); when Off, the input opens for the utterance only. Utterance audio is its own segment (`mode: active`, `declared: true`), synced like any other.
7. **App: recognition and response.** On-device recognizer on a tee subscriber (reuse `ElaborateWindow`'s recognizer setup); spoken replies through the existing `Speaker` with audio focus and barge-in (FR-032). `status`, `time`, `map` reuse the existing Quickhacks.
8. **Base: `POST /utterance`** (token-authenticated, like `/segments`): stores the utterance record (text, verb, segment id) and, for `capture` and unmatched utterances, **forwards one line to Marlin's existing `POST /inbox`** on `:7832` (the inbox's single writer; one-line contract per `marlin-adr-056`), with the segment id as the audio link. Phone-side queue when the base is unreachable, announced (FR-030).
9. **Device trials** on the harness phone.

**Out:** `query` execution — it brings a model in (`wearable-adr-008` §4) and needs its own design (answer length, spoken reply, offline queue). In this plan `query <text>` is parsed and **saved to the inbox with a "query" tag**, and the phone says it was saved. `task` mutations (done/defer) stay in the seeded voice task walk.

## Open decisions (operator)

- ✅ **O1. Consent for Active — decided 2026-10-09: PTT is always allowed.** Operator, verbatim: *"PTT is always allowed because I am actively pressing the button. I will have made the consent call prior to pushing it."* The per-mic consent set (FR-037) governs Passive only; the press itself is the consent act. `activeEnabled` (FR-016) still gates PTT per instance. To record in the spec as a note on FR-037 (T1).
- ✅ **O2. How an utterance ends — decided 2026-10-09 (operator: *"Agreed."*):** both. A second press ends it at once; otherwise it ends after **1.5 s of silence following speech**, capped at **30 s**. Because the button grounds the mic (T0), audio from ~0.5 s before the second press's key-down is silence and is trimmed, not recognized. Silence before any speech does not end the utterance (it waits for speech until the 30 s cap).
- ✅ **O3. `task` reply — decided 2026-10-09 (operator: *"Agreed"*):** speak the next surfaced task's title only (brief); "elaborate" for its detail — the same brief-first rule as `map`.

## Tasks (TDD for core)

| # | Task | Where |
|---|---|---|
| T0 | Trigger measurement on the harness phone; amend FR-031 per result | device + spec |
| T1 | Spec/ADR amendments: FR-001, FR-031 (per T0), ADR-008 note; `Select(ACTIVE)` refused | spec + core |
| T2 | Utterance session state machine | core |
| T3 | Verb parser; test that Active ignores the consent set (O1) | core |
| T4 | Base `POST /utterance` + forward to `:7832/inbox`; tests | base |
| T5 | Trigger interface (media button + soft trigger) | app |
| T6 | Utterance capture, recognition, response, queue | app |
| T7 | Device trials: each verb, unmatched → inbox with audio link, barge-in, base down → queued and announced, Off-mode utterance leaves mode Off | device |

## Execution tasks (2026-10-10, written for the build)

The table above is the outline; these sections are what each builder works from. **Task 1** (spec + `wearable-adr-008` amendments) is done by the controller. **Task 2** folds in T3 (same module, interdependent tests). **Task 5** folds in T6 (both edit `CaptureService.kt`). **Task 7** is the device trial, run by the controller with the operator **after the worn trial ends (21:54 2026-10-10)**: nothing is installed on Muninn before then.

**Global constraints (every task):**
- Match the surrounding code: KDoc density, naming, the pure-core / Android-app split. No new dependencies (Android SDK, JDK and the Python standard library only).
- Core stays pure: no Android, no clocks, no threads. Every time is passed in.
- TDD for core and base: tests first, each named for the behavior it pins.
- Build: `cd features/voice-capture/android && JAVA_HOME=/home/operator/.local/opt/jdk-17.0.20.1+1 ~/.local/opt/gradle-9.7.1/bin/gradle --offline -q :core:test :app:assembleDebug`. Base: `cd features/voice-capture/base && python3 -m pytest -q`.
- Never read anything under `~/Documents/vault/voice/` (live operator audio and transcripts; FR-015). Never install on or touch the phone (`adb`).
- Never print tokens or passwords.
- Commit on branch `004-voice-capture-stage0` with messages in the existing style (`feat(voice-capture): …`). Do not push.

### Task 2 — Core: utterance session, verb parser, Active is not selectable

Files: new `core/src/main/kotlin/lmf/voice/core/Utterance.kt` and `Verbs.kt` (+ tests); edit `Model.kt`, `ModeMachine.kt`, and any existing tests that select `Mode.ACTIVE`.

1. **Active can't be selected (FR-001 amended).** Add `OffCause.NOT_A_MODE("Off: Active isn't a mode. Press the button to speak a command.")`. `ModeMachine.select(target = ACTIVE)` returns the state unchanged with `Effect.Refused(ACTIVE, NOT_A_MODE)` (so the message reads "Can't switch to active: Active isn't a mode. Press the button to speak a command."). `NOT_A_MODE` is not in `SUSPENDING`. `Mode.ACTIVE` stays: it is the segment label for utterances. Toggle is unchanged (Off ↔ Passive). Update existing tests that raised Active to the new rule; do not delete a test's intent silently — where a test checked a guard rule using ACTIVE, re-express it with PASSIVE if the rule still applies.

2. **Verb parser (FR-028, FR-029), `Verbs.kt`.**
   ```kotlin
   sealed interface Verb {
       data class Capture(val text: String) : Verb
       data object Status : Verb
       data object Time : Verb
       data object Map : Verb
       data object Task : Verb
       data object Elaborate : Verb
       data class SetMode(val mode: Mode) : Verb   // PASSIVE or OFF only
       data class Query(val text: String) : Verb
       data class Unmatched(val text: String) : Verb
   }
   object VerbParser { fun parse(heard: String): Verb }
   ```
   - Parse the recognizer's **top guess only**; alternates are never used (FR-028: never executed speculatively).
   - Matching is on a normalized copy: lowercased, punctuation removed, whitespace collapsed, leading fillers (`uh`, `um`, `er`, `ah`, `okay`, `ok`, `hey`, `so`) dropped. Payload text (`Capture`, `Query`, `Unmatched`) comes from the **original** string: trimmed, and for `Capture`/`Query` with the keyword and one following `:`/`,`/`-` separator removed. Case preserved.
   - Whole-utterance verbs: `status`; `time` / `what time is it` / `whats the time`; `map`; `task` / `next task` / `whats next`; `elaborate`; `mode passive`; `mode off`.
   - Prefix verbs: `capture <text>`, `query <text>`. With nothing after the keyword → `Unmatched(original)`.
   - Anything else → `Unmatched(heard.trim())`, exactly the recognizer's text. A blank input → `Unmatched("")` (the app treats blank as unrecognized, below).
   - Tests: each verb and synonym; case and punctuation ("Capture: ring Skyline about the November date." → `Capture("ring Skyline about the November date.")`); fillers ("um, status"); a verb word inside a sentence is NOT a verb ("what's the status of the order" → Unmatched); "mode active" → Unmatched; empty capture → Unmatched.

3. **Follow-up for `elaborate` (O3), `Verbs.kt`.** `class Followup { fun note(verb: Verb, atMs: Long); fun target(atMs: Long): Verb? }`: remembers the last `Map` or `Task` reply; `target` returns it if within `ELABORATE_WINDOW_MS = 60_000`, else null. Any other verb clears it.

4. **Utterance session (FR-031 amended, O2, FR-032), `Utterance.kt`.** Pure state machine; the app feeds it events and performs effects in order.
   ```kotlin
   object UtterancePolicy {
       const val SPEECH_DBFS = -45.0        // frame RMS at or above this is speech (throat voice measured −17 to −35 dBFS; held button −101.5)
       const val END_SILENCE_MS = 1_500L    // O2
       const val MAX_MS = 30_000L           // O2
       const val RECOGNIZE_TIMEOUT_MS = 5_000L
       const val RESPOND_STALL_MS = 20_000L // mirrors AssistActivity's deadline
   }
   sealed interface UEvent { val atMs: Long
       data class Press(override val atMs: Long) : UEvent
       data class Level(val dbfs: Double, override val atMs: Long) : UEvent   // one per 20 ms frame
       data class Heard(val text: String?, override val atMs: Long) : UEvent  // final result; null = recognizer error/none
       data class Spoken(override val atMs: Long) : UEvent                    // the reply finished
       data class Tick(override val atMs: Long) : UEvent
   }
   sealed interface UEffect {
       data object OpenInput; data object CloseInput
       data object StartRecognizer; data object FinishRecognizer; data object CancelRecognizer
       data class Act(val verb: Verb) : UEffect     // app performs it, speaks the reply, then sends Spoken
       data object Unrecognized : UEffect           // app keeps the audio, queues an inbox line, says so, then Spoken
       data object StopSpeaking : UEffect
   }
   class UtteranceSession { val phase: Phase; fun on(e: UEvent): List<UEffect> }  // Phase: IDLE, LISTENING, RECOGNIZING, RESPONDING
   ```
   Transitions:
   - IDLE + Press → LISTENING (start = at, no speech yet): `[OpenInput, StartRecognizer]`.
   - LISTENING + Level ≥ SPEECH_DBFS → remember last speech at `atMs`.
   - LISTENING ends (→ RECOGNIZING, `[CloseInput, FinishRecognizer]`) on: a Press; or Level/Tick when speech was heard and `at − lastSpeech ≥ END_SILENCE_MS`; or Level/Tick when `at − start ≥ MAX_MS`. **Silence before any speech never ends it early** (only the cap does).
   - RECOGNIZING + Heard(non-blank) → RESPONDING: `[Act(VerbParser.parse(text))]`. Heard(null or blank) → RESPONDING: `[Unrecognized]`. Tick with `at − since ≥ RECOGNIZE_TIMEOUT_MS` → RESPONDING: `[CancelRecognizer, Unrecognized]`.
   - RECOGNIZING + Press → IDLE: `[CancelRecognizer]` (the operator abandoned it; the audio segment is still kept).
   - RESPONDING + Press → IDLE: `[StopSpeaking]` (barge-in: stop at once, start nothing; FR-032). RESPONDING + Spoken → IDLE: `[]`. Tick with `at − since ≥ RESPOND_STALL_MS` → IDLE: `[StopSpeaking]`.
   - Any event not listed for a phase is ignored (returns `[]`).
   - Tests for every row, plus: speech, 1.4 s silence, speech, 1.5 s silence → ends at the second silence; a 30 s monologue ends at 30 s; 10 s of silence then speech then 1.5 s silence ends normally; a press during RESPONDING produces exactly `[StopSpeaking]` and a later Spoken is ignored.

5. **Utterance gate.** `object UtteranceGate { fun refusal(cfg: Config, storageOk: Boolean): String? }`: `"Push-to-talk isn't enabled for this instance."` when `!cfg.activeEnabled`; `"Can't listen: phone storage is full."` when storage is low; else null. **No mic, consent or place check** (O1: the press is the consent act). A test pins that a consent set without the current mic, and away-from-home with an open mic, both still allow an utterance.

6. **Inbox lines (shared wording, pure).** `object InboxLine { fun forVerb(verb: Verb, segmentId: String): Pair<String, String>? }` returning `(wireVerb, text)` for the inbox-bound verbs only: `Capture` → `("capture", text)`, `Query` → `("query", text)`, `Unmatched` → `("unmatched", text)`; null otherwise. Unrecognized is sent as `("unrecognized", "")` by the app. (The base formats the final line; this only decides what is sent.)

### Task 4 — Base: `POST /utterance` and the inbox forwarder

Files: `base/voice_base/utterances.py` (new), `server.py`, `store.py` (only if shared helpers are reused), `__main__.py`, `tests/test_utterances.py` (new), `compose.snippet.yml`.

1. **`POST /utterance`**, bearer token like the other routes. Body ≤ `MAX_JSON_BYTES`: `{"schema": 1, "id": "<segment id>", "at_ms": int, "verb": "capture|query|unmatched|unrecognized", "text": str}`. Validate: `id` matches the segment-id pattern already used by `segments.py`; `at_ms` a non-negative int; `verb` in the set; `text` a string ≤ 2000 chars; for `unrecognized`, `text` must be empty; for the others, non-empty after stripping. 400 with a short error otherwise.
2. **Store** at `<data>/utterances/YYYY/MM/DD/<id>.json` (date from the id), written atomically with the store's durable-write helpers. Idempotent: identical bytes already stored → 200 `{"id", "result": "exists", "forwarded": bool}`; different content for the same id → 409. New → 201 `{"id", "result": "created", "forwarded": bool}`.
3. **Inbox line** (pure function, tested): text has every control character (including `\r`, `\n`, `\t`) replaced by a space, runs of spaces collapsed, stripped, and is capped at 1000 characters (with `…`). Lines:
   - capture → `{text} (voice capture, audio {id})`
   - query → `Query: {text} (voice, not answered yet, audio {id})`
   - unmatched → `{text} (voice, no command matched, audio {id})`
   - unrecognized → `Voice note the phone couldn't make out (audio {id})`
   (Marlin's `/inbox` adds its own `- YYYY-MM-DD HH:MM — ` prefix; it is the inbox's single writer, `marlin-adr-056`.)
4. **Forwarding.** `VOICE_BASE_INBOX_URL` (env; e.g. `http://host.docker.internal:7832/inbox`). On a new utterance, try one forward synchronously (timeout 3 s): `POST` the line as `text/plain; charset=utf-8`. Marlin answering 200 → write a `<id>.forwarded` marker (durable). Otherwise leave it pending. A forwarder pass (every 30 s, in its own daemon thread started from `__main__`) retries every utterance without a marker, oldest first, and never raises. Unset URL → nothing is forwarded, everything stays pending, and `/status` says so. Never forward the same id twice once marked.
5. **`/status`** gains `"utterances_pending": <count without a marker>` and `"inbox_forwarding": true|false` (URL set).
6. **Compose:** `compose.snippet.yml` gains `VOICE_BASE_INBOX_URL=http://host.docker.internal:7832/inbox` and `extra_hosts: ["host.docker.internal:host-gateway"]`. The live `~/git/docker-compose.yml` is NOT edited by this task (the controller deploys after the trial).
7. Tests: validation cases; created / exists / conflict; forward success writes the marker; Marlin down → pending, retried by the pass, marked once; forwarding disabled; the line sanitizer (newline injection becomes one line); auth required. Use a real local HTTP server as the stand-in Marlin (no mocks of the code under test).

### Task 5 — App: trigger, utterance capture, recognition, replies, queue

Files: `CaptureService.kt` (main), new `UtteranceRunner.kt` (or similar) for the Android side of the session, `Prefs.kt`, `SettingsActivity.kt`, `BaseClient.kt` or a new `UtteranceSync.kt`, `MapClient.kt`, manifest as needed.

1. **Settings:** `Prefs.activeEnabled` (default false, FR-016) with a switch "Push-to-talk (spoken commands)"; `Prefs.config()` passes it through.
2. **Trigger interface (FR-014), two implementations:**
   - **Headset button:** a `MediaSession` created in `CaptureService.onCreate`, active while the service runs, released in teardown. `onMediaButtonEvent`: act on `KEYCODE_HEADSETHOOK` (79) and `KEYCODE_MEDIA_PLAY_PAUSE`, **on ACTION_UP only, repeatCount 0** (a press is down then up; T0). Consume the event. Android delivers media buttons to the most recent *playing* session: give the session a `PlaybackState` of `STATE_PLAYING` and, if needed, play a short silent `AudioTrack` once at start so it becomes the media-button receiver. Log each press with tag `VoicePtt`. ⚠️ Delivery on Muninn is unverified: Task 7 checks it.
   - **Soft trigger:** a "Speak" action on the ongoing notification (`ACTION_UTTER = "lmf.voice.UTTER"`).
   - Both post a `Press` to the agent thread.
3. **On a press (agent thread):** if `UtteranceGate.refusal` is non-null, speak it and stop. Otherwise call `controller.tick(now, storageOk)` first (FR-036: a press at home resumes a pending suspension), then feed `UEvent.Press` to the session and perform its effects. A press while the session is busy goes to the session as well (barge-in and second-press end are the session's rules).
4. **Effects:**
   - `OpenInput`: start an utterance segment (`SegmentIds.make` at the wall-clock press time; `mode = ACTIVE`, `declared = true`, `mic = controller.state.mic`) with its own `OpusSegmentWriter` in the segments folder, so it syncs like any segment. **When Passive is running**, subscribe to the live `FrameTee` (capacity 1_600 frames, i.e. more than 30 s) and drain it on a dedicated thread. **When Off**, open a capture for the utterance only, with **the same pinning and per-frame route check as `startCapture`** (SC-007 applies to utterances too); refactor the shared parts of `startCapture` rather than copy them. The standing mode never changes.
   - Every frame drained: write to the utterance writer, compute RMS dBFS and post `UEvent.Level`, and write the PCM to the recognizer's pipe.
   - `StartRecognizer`: `SpeechRecognizer.createOnDeviceSpeechRecognizer`, fed from a `ParcelFileDescriptor.createPipe()` via `RecognizerIntent.EXTRA_AUDIO_SOURCE` (+ `EXTRA_AUDIO_SOURCE_CHANNEL_COUNT = 1`, `EXTRA_AUDIO_SOURCE_ENCODING = ENCODING_PCM_16BIT`, `EXTRA_AUDIO_SOURCE_SAMPLING_RATE = 16000`), so the recognizer never opens the mic itself (one input, FR-021). Below API 33, or if on-device recognition is unavailable, the final result is `Heard(null)`. ⚠️ Whether Muninn's on-device recognizer accepts an external audio source is unverified: Task 7 checks it.
   - `FinishRecognizer`: close the pipe's write end and call `stopListening()`; the final result arrives as `Heard(top guess or null)`. `CancelRecognizer`: `cancel()` + destroy.
   - `CloseInput`: unsubscribe / stop the utterance capture, seal the utterance segment.
   - Audio focus: request `AUDIOFOCUS_GAIN_TRANSIENT` at `OpenInput` (US6 scenario 5: media pauses for the utterance and the reply) and release it when the session returns to IDLE. Passive itself never takes focus (FR-025).
   - `Act(verb)`: perform it (below), speak the reply with the existing `Speaker`, then post `Spoken`. `StopSpeaking`: `speaker.stop()`.
   - `Unrecognized`: queue `("unrecognized", "")` for the base and say "Couldn't make that out. The audio is kept."
   - A Tick to the session every 250 ms while it is not IDLE.
5. **Verbs:**
   - `Capture` / `Query` / `Unmatched` (non-blank): queue the utterance (below) and reply after one immediate send attempt: delivered and forwarded → `capture`: "Captured." / `query`: "Saved your question to the inbox. I can't answer questions yet." / `unmatched`: "Captured to the inbox."; delivered but not forwarded → "Saved on the base. It goes to the inbox when Marlin answers."; not delivered → "Saved on the phone. It goes to the inbox when the base answers." (FR-030: the queue is announced).
   - `Status` → `LiveLine.status(CaptureService.live(...))`. `Time` → `TimePhrasing.say(...)`.
   - `Map` → the brief map exactly as `AssistActivity` builds it (`MapClient` + `MapCache` + `MapSpeech`). `Task` → the `next_up` section's text from the same `/api/map` response (extend `MapClient`'s result with the sections list; `id`, `text`); failure → "Next up is unknown: the cockpit isn't answering."
   - `Elaborate` → `Followup.target(now)`: Map → the verbose map; Task → `next_up` from `/api/map?detail=verbose`; null → "Nothing to elaborate on." Every Map/Task reply calls `Followup.note`.
   - `SetMode(PASSIVE)` → `controller.select(PASSIVE)`; reply "Passive on." if the mode is now Passive, else the refusal's message. `SetMode(OFF)` → `controller.select(OFF)`; reply "Off."
6. **Utterance queue (FR-030):** each inbox-bound utterance is a JSON file `filesDir/utterances/<id>.json` (`{"schema": 1, "id", "at_ms", "verb", "text"}`), written atomically before any send. Sent by `POST /utterance` with the bearer token; 200/201 → delete the file; 400 → move it to `segments/quarantine/` (it then counts as kept aside) and alert; 401 or no answer → keep and retry on the existing 30 s sync tick. The ongoing notification's backlog line includes waiting utterances.
7. **Teardown:** an utterance in progress at Stop/teardown is cancelled, its segment sealed, the recognizer destroyed, the MediaSession released, focus abandoned.
8. Build must pass; no device install.

### Task 7 — Device trials (controller + operator, after 21:54)

Install the build (verify the APK's md5 against the commit build), then on Muninn: media-button delivery to the session (logcat `VoicePtt`); each verb; unmatched → `Inbox.md` line with the audio id; capture with the base down → "saved on the phone", then delivered; barge-in; a press in Off leaves the mode Off and the segment is `mode: active, declared: true`; second-press end; silence end; recognizer fed from the pipe. Results and any rulings go in the Outcome section below and in `Hardware/muninn.md`.
