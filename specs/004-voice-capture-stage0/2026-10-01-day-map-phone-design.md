# Day map, phone side — design

**Date:** 2026-10-01
**Status:** design approved in conversation (operator: *"Looks good."*); spec awaiting operator review
**Feature:** `features/voice-capture` (Android app + core)
**Host side (shipped):** cockpit `GET /api/map?detail=brief|verbose`, spec `cockpit/docs/superpowers/specs/2026-10-01-voice-map-design.md`, live in production 2026-10-01 (cockpit PR #13)
**Decision records:** `wearable-adr-001` (local-first), `wearable-adr-003` (announced degradation), `wearable-adr-012` (suspend/restore), Marlin vault `Projects/wearable-marlin-terminal-commands.md` (Quickhacks)

---

## Intent (operator's words)

- The `map` Quickhack is expected to be the most used: *"I feel like a map voice command is going to have the highest profile and get the most use."*
- **Brief first; "elaborate" for more:** *"if I get a brief, and the following word is \"elaborate\", it sends the verbose."*
- **A cache spoken with its age:** *"Time-stamp-Stated cached copy on phone?"*; *"always speak it with the age."*
- **Barge-in:** *"Active mode always interrupts the response, so if I hear 9 days old. I click PTT to skip."*
- **The hold is a slot:** *"I should be able to select which command is \"slotted\" into Hold."*
- **Infrastructure first, simply:** *"Build as much as we can now, focusing on infrastructure."*; *"No need to over-engineer."*

## Consent (recorded in the vault's `Hardware/wearable-rig.md`)

Operator, 2026-10-01: *"I got approval to work on it tonight, and for the throatmic to be always passive at home."* The phone mic is approved for development and testing tonight; the throat mic for always-on Passive at home. **Enforcement is Android's mic permission. The app adds no consent mechanism.** Speaking needs no microphone; only "elaborate" listens.

## Goals

1. A spoken command, chosen by a setting, runs on the side-button hold (and on a fallback tile).
2. `map` speaks the phone's live line, then the cockpit's brief map; when the cockpit doesn't answer, it speaks the last good map **age first**.
3. Any trigger press during speech stops it at once.
4. After a brief, a short listening window takes "elaborate" and speaks the verbose map.

## Non-goals

- Background cache refresh (seeded; the cache refreshes on every successful request).
- The full Quickhack vocabulary; only "elaborate" is matched. `capture`, `query` and `mode` wait for PTT.
- `task` in the slot (the map's "next up" already says it).
- Any in-app mic-consent mechanism.

## Architecture

```
side-button hold (ACTION_ASSIST)  ─┐
quick-settings "slot" tile        ─┴─► QuickhackRunner (app)
                                         │ reads Prefs.holdSlot
                                         ▼
                              Quickhacks registry (core, pure)
                       map │ status │ time   → each returns words to speak
                                         │
              map: MapClient (app) ── GET cockpit /api/map?detail=brief (basic auth)
                     │ success → MapCache.save(text, generated_at)
                     │ failure → MapCache.load() → MapPhrasing.aged(...)   (core, pure)
                                         ▼
                              Speaker (app): TextToSpeech, interruptible
                                         │ brief finished
                                         ▼
                 ElaborateWindow (app): on-device SpeechRecognizer, ~4 s
                     "elaborate" (Matcher, core) → MapClient verbose → Speaker
```

**Split:** every decision about *what to say* lives in `core` as plain Kotlin with unit tests: live-line text, age phrasing, cache-or-fresh, slot resolution, matching "elaborate". `app` holds only Android glue: speech, network, the assistant role, the tile, the recogniser.

### Units

| Unit | Module | Owns |
|---|---|---|
| `Quickhacks` | core | The registry: name → command. `resolve(slot)` falls back to `map` for an unknown or empty slot. |
| `LiveLine` | core | *"Passive, home."* plus *"3 segments waiting to sync."* / *"1 kept aside."* only when non-zero. |
| `MapPhrasing` | core | `fresh(text)`; `aged(text, generatedAt, now)` → *"From 7:40 this morning: …"*, *"From yesterday at 18:20: …"*, *"This map is 9 days old: …"*; `none()` → *"No map yet; the host hasn't answered since the app started."* |
| `ElaborateMatcher` | core | Whether a recognised utterance is "elaborate" (case-insensitive; tolerant of a leading "uh", trailing punctuation). |
| `MapClient` | app | `GET {cockpitUrl}/api/map?detail=…` with basic auth, 5 s timeout, returns `text` and `generated_at` or null. |
| `MapCache` | app | Last good brief and verbose with `generated_at`, in app-private storage. |
| `Speaker` | app | `TextToSpeech` wrapper: `speak(text, onDone)`, `stop()`; holds audio focus while speaking. |
| `ElaborateWindow` | app | After a brief: listens about 4 s with on-device recognition, if `RECORD_AUDIO` is granted; otherwise does nothing. |
| `AssistActivity` | app | Handles `android.intent.action.ASSIST`: runs the slotted command, no visible UI. |
| `SlotTileService` | app | Quick-settings tile that runs the slotted command. |
| `Prefs` | app | Adds `cockpitUrl`, `cockpitUser`, `cockpitPassword`, `holdSlot` (default `map`). |

### Behaviour

- **Order spoken for `map`:** the live line, then the map text.
- **Fresh vs cached:** a map from the cockpit is spoken as is. On no answer, the cached copy is spoken age-first. It is never refused for being old (operator: *"always speak it with the age"*).
- **Barge-in:** a trigger press (hold or tile) while `Speaker` is speaking stops speech and starts nothing else. The next press runs the command. This amends **FR-032**: audio focus is held while speaking and released on completion **or interruption**.
- **"Elaborate":** only after a **brief map**. If the verbose fetch fails, the cached verbose is spoken age-first, or *"No longer version cached."*
- **`status`:** the live line plus the declared mic (reuses `ModeDisplay`).
- **`time`:** *"It's 7:42."* (12- or 24-hour clock, following the phone's setting).
- **Credentials:** written to the phone by `adb run-as`, the way the base token was. They never pass through chat and never appear in logs or speech.

## Failure handling

| Failure | Behaviour |
|---|---|
| The cockpit is unreachable, or returns an error | Cached map, age first; no cache gives `none()` |
| Bad credentials (401) | As unreachable, plus *"The cockpit refused the login."* before the cached map |
| Text-to-speech isn't ready | Wait up to 2 s for it to initialise; then a notification carrying the text |
| Mic permission off | No listening window; brief only, silently |
| Recogniser unavailable, or hears nothing | The window closes silently |
| Slot set to an unknown name | `map` (and Settings shows the fallback) |

## Testing

- **Core (JVM unit tests):** live-line variants; age phrasing across today, yesterday and days; cache-or-fresh selection; slot resolution and fallback; the matcher's accepts and rejects.
- **On the A16 (checklist, tonight):**
  1. The side-button hold can be assigned to the app and speaks the map. If One UI refuses, record it and use the tile.
  2. The tile speaks the map.
  3. A press during speech stops it.
  4. With the cockpit unreachable: the cached map is spoken age-first.
  5. "Elaborate" within the window gives verbose (phone mic, tonight's grant).
  6. Changing the slot to `time` or `status` changes what the hold says.

## Seeded, not built

- Background refresh of the cache while the cockpit answers (trigger: stale caches in real use).
- The full Quickhack vocabulary through the same matcher (trigger: PTT and the throat mic).
- `elaborate` after any brief answer, not just `map` (open in the host spec).
