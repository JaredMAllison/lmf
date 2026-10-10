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
