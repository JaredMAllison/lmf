# Feature Specification: Voice Capture — Stage 0 (declared modes, passive keep-all, guarded)

**Feature Branch**: `004-voice-capture-stage0`
**Created**: 2026-09-21
**Revised**: 2026-09-22 — scope expanded; see `## Revision history`
**Status**: Draft — plans 1 (pure core) and 2 (base) implemented

**Input (2026-09-21)**: Operator description: "Stage 0 on the A16: two modes, active and passive, and off. Active has a listener and can execute commands. Passive just logs. Easy toggle, ideally bound to a button on the phone edge. Passive with an open mic only works on my home network; passive can work away from home with the throat mic, as long as I can toggle it off if somebody starts to talk to me. We will get consent before wearing it around the house."

**Input (2026-09-22)**: Proposal 1b ordered — throat-mic chain, carrier, no second phone, no power bank. Operator decisions this session: absorb the throat mic into Stage 0; mic identity **declared, with presence detection underneath**; build a purpose-built Android app rather than a Termux script; build the live transcript now rather than defer it ("I'm worried about anything I put off becoming technical debt later"); Active in scope, triggered by the kit's PTT; fixed verbs with unrecognised speech captured verbatim; PTT works in Off, bounded to the hold.

**Governing decisions**: `wearable-adr-001` (local-first capture, accepted) · `wearable-adr-002` (provenance ladder, accepted) · `wearable-adr-003` (failover is a legible mode, accepted) · `wearable-adr-008` (three declared modes, passive keep-all, **proposed**) · `wearable-adr-009` (purpose-built Android app, **proposed**) · `marlin-adr-005` (mode is operator-declared) · `marlin-adr-040` (universal capture, gated response) · `marlin-adr-049` (voice is an LMF feature) · `marlin-adr-067` (transcripts get their own Loom index — **proposed, not yet on `main`**) · `wearable-adr-010` (home means base answered off-VPN, accepted). Project: Marlin `Projects/wearable-marlin-terminal.md`, Stage 0.

**Scope**: Off, Passive and Active; the mode guard; declared mic identity with detach detection; local capture; sync to the base; transcription into a transcript store (not the inbox); and the Live Privacy Feed. **Out of scope**: transcript processing (what moves from transcripts into the inbox or vault), location tagging (`wearable-adr-006`), connectivity tiers beyond home Wi-Fi and a reachable base, and open-ended natural-language commands.

## User Scenarios & Testing *(mandatory)*

### User Story 1 — Passive capture lands in the vault without touching anything (Priority: P1)

The operator sets the phone to Passive and goes about his day, thinking aloud. Hours later, what he said is in the **transcript store** as text, marked voice-origin and linked to the original audio. He did nothing after choosing the mode.

Transcripts do **not** go to the inbox. Passive keep-all produces hours of text a day, and the inbox is the operator's verbatim capture buffer. Moving material from transcripts to the inbox or vault is a separate processing step, out of scope for Stage 0 (operator, 2026-09-21).

**Why this priority**: This is the core loop of the whole wearable project: *speak, and have it land in the vault, transcribed, without touching anything.* It is also the cognitive support the operator names as the reason for passive keep-all: he cannot reliably decide in the moment what to keep.

**Independent Test**: Set Passive, speak several distinct sentences over an hour, leave the phone alone, then check the transcript store on the base and the audio archive.

**Acceptance Scenarios**:

1. **Given** the phone is in Passive with a permitted mic, **When** the operator speaks and then leaves the phone alone, **Then** the speech appears in the transcript store as text marked voice-origin, each entry linked to its audio by id, and **nothing is written to the inbox**.
2. **Given** audio has been captured, **When** the base is unreachable, **Then** capture continues, audio is kept on the phone, and it syncs when the base is reachable again, with nothing lost.
3. **Given** audio has been transcribed, **When** the operator opens the linked audio, **Then** it plays the exact utterance behind the transcript. The audio is the witness; the transcript is derived.

---

### User Story 2 — One easy toggle between Off and Passive (Priority: P1)

The operator changes mode with a single action and can always see which mode he is in.

**Why this priority**: Off is how he stops recording when a conversation starts. If switching takes more than one action, it will not happen in time, and the consequence is legal exposure (ORS 165.540), not just a missed capture.

**Independent Test**: From each mode, switch to the other with one action, and confirm that the displayed mode and the actual recording state match every time.

**Acceptance Scenarios**:

1. **Given** Passive, **When** the operator performs the toggle action, **Then** recording stops within 2 seconds and the mode shows Off.
2. **Given** Off, **When** the operator performs the toggle action, **Then** the mode shows Passive if the guard allows it; otherwise it stays Off and says why.
3. **Given** any mode, **When** the operator glances at the phone, **Then** the current mode is visible without unlocking or opening an app.

---

### User Story 3 — The guard lowers the mode, never raises it, and always says so (Priority: P1)

If the operator leaves home in Passive with an open mic, the system drops to Off and tells him. It never switches into Passive by itself.

**Why this priority**: This implements the legal and consent line in `wearable-adr-008`. An open mic recording in public without notice is a Class A misdemeanour in Oregon. A silent downgrade would break the operator's trust that the mode shown is the mode running (`wearable-adr-003`).

**Independent Test**: Set Passive at home on the built-in mic, make the base unreachable, and check that the mode drops to Off with an announcement. Restore reachability and check that the mode stays Off.

**Acceptance Scenarios**:

1. **Given** Passive on an open mic, **When** the base stops answering on the home network, **Then** within 60 seconds recording stops, the mode becomes Off, and a notification states the reason.
2. **Given** a guard-forced Off, **When** home reachability returns, **Then** the mode stays Off until the operator changes it.
3. **Given** the mic type cannot be determined, **When** the operator selects Passive away from home, **Then** it is refused, because an unknown mic is treated as an open mic.

---

### User Story 4 — Declared mic identity, revoked by detachment (Priority: P1)

The operator plugs in the throat-mic chain and confirms once what it is. When the chain comes out — which on a double-duty phone happens many times a day — capture stops immediately and the declaration is revoked.

**Why this priority**: Absorbing the throat mic into Stage 0 makes this the legal surface. The software cannot distinguish a laryngophone from any other 3.5mm mic on the same adapter, so identity is **declared**, not inferred. But a declaration that survives the mic's removal would leave the system recording the room on the built-in mic while believing it is on a throat mic — away from home, in Passive. That is the exact silent degradation `wearable-adr-003` forbids.

**Independent Test**: Declare the throat mic, enter Passive away from home, unplug the chain, and confirm recording stopped, the mode is Off, the reason is announced, and the segment recorded up to the unplug is intact.

**Acceptance Scenarios**:

1. **Given** an external audio device is attached, **When** the operator confirms the prompt, **Then** the mic identity is set and Passive becomes selectable under the guard's rules for that mic.
2. **Given** Passive on a declared throat mic, **When** the chain is detached, **Then** capture stops before any built-in-mic frame is written, the current segment is sealed and queued, identity reverts to unknown, and the mode becomes Off with the reason announced.
3. **Given** a detach-forced Off at home, **Then** capture does **not** continue on the built-in mic, even though the guard would permit Passive there.
4. **Given** the chain is reattached, **When** the operator taps the prompt once, **Then** the mic is declared and Passive is set in the same action.

---

### User Story 5 — Off is provable to the other person (Priority: P2)

Someone asks about the recording. The operator says the disclosure phrase, shows them the live screen, switches Off, and they watch the words stop.

**Why this priority**: The disclosure phrase ends *"I can turn it off and prove that it's off."* Absorbing away-from-home Passive into Stage 0 made that promise part of Stage 0. It is what makes throat-mic Passive in public socially workable, and it extends FR-003's visibility from the wearer to a bystander.

**Independent Test**: Open the privacy screen in Passive, speak, switch Off while it is still open, and confirm the display stops producing text while speech continues.

**Acceptance Scenarios**:

1. **Given** Passive with the privacy screen open, **When** the operator speaks, **Then** text appears and an input-level indicator moves.
2. **Given** the privacy screen is open, **When** the operator switches to Off, **Then** no further text appears and the level indicator flatlines while he continues speaking.
3. **Given** the privacy screen, **When** it is displayed, **Then** it has written nothing to storage — it is a disposable display, not a record.
4. **Given** on-device recognition is unavailable on this handset, **When** the privacy screen is opened, **Then** it shows the input-level indicator alone and states that transcription is unavailable.

---

### User Story 6 — Active: press, speak, it happens (Priority: P2)

*(2026-10-10: on this kit the button grounds the mic while held, so read "hold" below as "press, then speak"; FR-031.)*

The operator holds the kit's PTT, says "capture: ring Skyline about the November date", releases, and hears a short confirmation in the earpiece.

**Why this priority**: Active is what makes the rig an assistant rather than a recorder. It is scoped tightly on purpose — a fixed verb set, no model in the loop.

**Independent Test**: For each verb, hold the trigger, speak the command, release, and confirm both the spoken confirmation and the resulting vault change. Then speak something outside the verb set and confirm it was captured verbatim rather than refused.

**Acceptance Scenarios**:

1. **Given** any mode, **When** the operator holds the trigger and speaks a known verb, **Then** the command executes and a spoken confirmation is returned.
2. **Given** any mode, **When** the utterance matches no verb, **Then** the raw text is appended verbatim to `Inbox.md`, linked to its audio, and the confirmation says it was captured.
3. **Given** the base is unreachable, **When** a base-dependent verb is spoken, **Then** it queues, and the confirmation says so.
4. **Given** mode is Off, **When** the operator holds the trigger, **Then** the mic opens for the duration of the hold only, the resulting segment is marked declared, and the mode remains Off afterwards.
5. **Given** media is playing, **When** the trigger is held, **Then** playback pauses for the hold and the response, and resumes afterwards.

---

### User Story 7 — The capture keeps running through Samsung background limits (Priority: P2)

The capture agent survives a full day and an overnight idle on the Galaxy A16 without being killed by battery management, and if it does die, the operator is told.

**Why this priority**: The project names Samsung's background-killing as the largest software risk. `wearable-adr-009` argues that a current-SDK app largely removes it; this story is the measurement that turns that argument into a result.

**Independent Test**: Leave the agent running 8 hours, including screen-off and idle periods, then read the liveness record on the base for gaps.

**Acceptance Scenarios**:

1. **Given** the agent is running, **When** 8 hours pass including screen-off idle, **Then** the base's liveness record shows no gap longer than 5 minutes.
2. **Given** the agent stops unexpectedly, **When** its liveness signal lapses, **Then** the base records the lapse and the operator is notified on his next contact with the system. The failure is visible, not silent.

### Edge Cases

- The phone storage fills up: capture stops with an announcement, and synced audio can be cleared.
- The base is up but transcription is behind: audio still syncs; transcripts arrive late and in order.
- A sync is interrupted mid-file: no partial file is transcribed or duplicated.
- The phone reboots: the agent does not start in Passive on its own. After a reboot the mode is Off until the operator sets it (the never-raise rule).
- A toggle is pressed during a guard-forced downgrade: the guard's Off wins, and the reason is shown.
- The disclosure phrase: in Stage 0 it is ordinary speech and is captured like anything else. No recognition.
- The recognizer stalls: frames to the live feed are dropped; frames to the segment writer never are.
- Media plays in the room during Passive: the segment is marked `media_playing` so the contamination is visible downstream rather than silent.

## Requirements *(mandatory)*

### Functional Requirements — modes and guard

- **FR-001**: *(Amended 2026-10-10, plan 7: operator, "PTT mode = Active.")* The system MUST offer two standing modes (Off, Passive) chosen only by the operator, plus **Active utterances**, each started only by the trigger (FR-031); an utterance never changes the standing mode. `active` remains a segment label. It MUST never enter Passive or start an utterance on its own, **except to restore exactly the mode the operator chose, after a guard suspended it** (FR-036; `wearable-adr-012`, `lmf-adr-031`).
- **FR-002**: The system MUST allow switching between Off and Passive with one operator action. A quick-settings tile or notification action is acceptable; the phone's side button is preferred if bindable without paid software.
- **FR-003**: The current mode MUST be visible without unlocking the phone or opening an app.
- **FR-004**: In Passive, the system MUST keep all captured audio. It MUST NOT depend on the operator declaring what to keep.
- **FR-009**: "At home" MUST mean the base answered over a network that is **not a VPN**, not merely that a known Wi-Fi network is connected. An answer over a VPN MUST NOT count, because WireGuard reaches the base from anywhere (`wearable-adr-010`, amended 2026-09-29).
- **FR-010**: Passive with an open or unidentified mic MUST be allowed only at home. When that condition fails, the system MUST drop to Off within 60 seconds and announce the reason.
- **FR-011**: The system MUST treat an unidentified mic as an open mic.
- **FR-012**: After any restart, the mode MUST be Off until the operator sets it.
- **FR-016**: The feature MUST ship disabled by default, with Passive enabled per instance in configuration (LMF Covenant, consent-first; `wearable-adr-008` §8).
- **FR-017**: Mic identity MUST be **declared by the operator** at attach time. The system MUST NOT infer identity from the port, from signal characteristics, or from history.
- **FR-018**: On device detachment the system MUST, in order: stop capture before any frame from a different input is written; seal and queue the current segment; revoke the declared identity; set the mode to Off; announce the reason. This MUST hold even where the guard would permit Passive on the fallback mic.
- **FR-019**: On reattachment the system MUST offer a single action that both declares the mic and sets Passive. Declining MUST leave the mode Off with the mic declared.
- **FR-037**: *(Added 2026-10-09, plan 5.)* Passive MUST run only on a mic type the instance has consented to. The consent set MUST default to empty. A refusal or stop for lack of consent MUST name the reason. UNKNOWN counts as OPEN (FR-011). Household consent is given per mic (`wearable-adr-008` §7): the 2026-09-30 consent covered the throat mic only. *(2026-10-10, plan 7 O1)* The consent set governs Passive only: an Active utterance is allowed on any mic, because the press is the operator's consent act (operator: "PTT is always allowed because I am actively pressing the button.").
- **FR-020**: *(Amended 2026-09-30, `wearable-adr-012`.)* An **operator** Off MUST be sticky: nothing but the operator raises it. A **guard-forced** Off for `AWAY_FROM_HOME`, `UNKNOWN_MIC`, `STORAGE_FULL`, `DISABLED`, `MIC_NOT_CONSENTED` (2026-10-09, plan 5) or `MIC_UNDECLARED` (2026-10-10) suspends the operator's mode instead (FR-036). A detach- or attach-forced Off clears it, because the mic changed.

- **FR-036**: When the condition behind a suspending guard Off lifts, the system MUST restore the suspended mode, after re-checking every guard condition, and MUST announce what was restored, how long ago the operator chose it, and what had paused it (`lmf-adr-031` rules 3 and 7). An operator Off, a mic change or a restart MUST clear any suspension. Push-to-talk at home MUST also resume a pending suspension (plan 7, with the trigger).

### Functional Requirements — capture and the audio path

- **FR-005**: Audio MUST be saved on the phone at capture time, before any network activity, and MUST survive loss of connectivity (`wearable-adr-001`).
- **FR-006**: Audio MUST sync to the base when the base is reachable, and MUST NOT be removed from the phone until the base has confirmed receipt.
- **FR-008**: Audio MUST be stored outside the vault; the vault holds text and the id only (`wearable-adr-002` §3).
- **FR-021**: The system MUST open exactly one audio input and fan frames out to subscribers. The segment writer MUST be privileged: when a subscriber cannot keep up, frames to that subscriber are dropped and frames to the writer are not.
- **FR-022**: Passive capture MUST NOT perform voice-activity detection. The recorder keeps everything; skipping silence is the transcriber's job, and skipped spans MUST be recorded.
- **FR-023**: Audio MUST be encoded as Opus, mono, 16 kHz, at a configured bitrate defaulting to 24 kbps. The bitrate MUST be recorded on the segment.
- **FR-024**: Segments MUST carry `media_playing` for spans during which another application held audio focus.
- **FR-025**: Passive capture MUST NOT request audio focus. Only an Active trigger may pause other media.

### Functional Requirements — base, storage and transcripts

- **FR-007**: The base MUST transcribe synced audio into a **transcript store separate from the inbox**. Each entry is marked voice-origin and derived, records the model that produced it, and is linked to its audio by a stable id (`wearable-adr-002`). Stage 0 MUST NOT write to the inbox except via FR-028.
- **FR-013**: The capture agent MUST emit a liveness signal the base records, and a lapse MUST be surfaced to the operator.
- **FR-015**: Passive audio and its transcripts MUST NOT be processed or stored by any third party. They MUST remain on the operator's phone, the base, and the backup tier — and MUST be encrypted at rest on any shared machine. (Ivy is named as the backup target and is a shared box.)
- **FR-026**: The transcript store MUST have its own search index, separate from the vault's, and MUST NOT be indexed into the vault index (`marlin-adr-067`).
- **FR-027**: Expiry from the base's working storage MUST be a **tiering** operation to the backup tier, never a deletion (`wearable-adr-002` §4).

### Functional Requirements — Active

- **FR-014**: Active MUST be triggered through an interface with at least two implementations: a hardware press-to-talk button and an on-screen or quick-settings control. Active MUST remain usable if the hardware button is unavailable.
- **FR-028**: Active MUST match utterances against a fixed, pre-authorized verb set. Any utterance that matches no verb MUST be appended verbatim to `Inbox.md` and linked to its audio. An unmatched utterance MUST NOT be refused, discarded, or executed speculatively.
- **FR-029**: No verb in the set may delete or overwrite. Every verb MUST append or set a field.
- **FR-030**: Utterance parsing MUST happen on the phone. Verbs requiring the base MUST queue when the base is unreachable, and the queue MUST be announced (`wearable-adr-001`, `wearable-adr-003`).
- **FR-031**: *(Amended 2026-10-10, plan 7 T0: the kit's button grounds the mic while held, so hold-to-talk records silence.)* The Active trigger MUST function in any standing mode, including Off. **A press (down and up) starts an utterance; the utterance ends at a second press, or 1.5 s of silence after speech, or 30 s, whichever is first.** It MUST open the input only for the utterance, mark the resulting segment declared, and MUST NOT change the mode.
- **FR-032**: *(Amended 2026-10-01, day map design.)* The system MUST hold audio focus while a spoken response plays and MUST release it when the response completes **or is interrupted**. A trigger press during a spoken response MUST stop it at once and start nothing else (barge-in).

### Functional Requirements — the Live Privacy Feed

- **FR-033**: The privacy feed MUST render from the same input stream as capture, MUST write nothing to storage, and MUST use on-device recognition only.
- **FR-034**: When the mode is Off, the privacy feed MUST produce no text and MUST show a flat input level, because no stream exists to draw from.
- **FR-035**: Where on-device recognition is unavailable, the privacy feed MUST degrade to an input-level indicator and MUST announce the degradation.

### Key Entities

- **Mode**: Off, Passive or Active; who set it (operator or guard) and why; when.
- **Capture segment**: a contiguous stretch of audio. Id, start and end time, mic type (open, throat, unknown), declared vs. passive, mode at capture, codec and bitrate, `media_playing`, sha256, sync state.
- **Transcript entry**: the text derived from one segment. Segment id, transcription model, time transcribed, provenance marker (derived), skipped-silence spans.
- **Liveness record**: timestamped signals from the capture agent, used to find gaps.
- **Guard event**: a forced downgrade. Time, prior mode, cause (away from home / mic detached / unknown mic / storage).
- **Command**: verb, arguments, raw text, source segment id, execution state (executed / queued / captured-unmatched).

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: Words spoken in Passive appear in the transcript store with no operator action after mode selection, and 100% of synced segments get a transcript entry.
- **SC-002**: Zero audio segments are lost across a disconnect / reconnect cycle.
- **SC-003**: The toggle changes mode in one action, and the displayed mode matches the actual recording state in 100% of trials.
- **SC-004**: Leaving home in Passive on an open mic results in Off within 60 seconds, announced, in 100% of trials.
- **SC-005**: The capture agent runs 8 hours on the A16, including idle, with no liveness gap over 5 minutes. **This is the pass criterion for the Samsung background-limit risk.** A fail is also a valid result: it moves the dedicated-phone decision earlier.
- **SC-006**: The operator judges the transcripts **useful** to him. This is not an accuracy score; it is his own judgement, and the assumption the whole project rests on.
- **SC-007**: On detach, no frame from a fallback input is ever written to a segment declared as throat mic. Measured across 20 detach trials, including detaches during active speech.
- **SC-008**: For any utterance not matching a verb, an inbox entry exists. No utterance produces silence, and none produces an unintended write. Verified by property test over generated inputs plus 20 spoken trials.
- **SC-009**: With the privacy screen open, switching to Off stops new text within 1 second while speech continues, in 100% of trials.

## Assumptions

- The phone is the operator's Galaxy A16, doing double duty as handheld and capture device (Proposal 1b excludes the second phone and the power bank). The mic chain is therefore detached many times a day by design, which is why FR-018 exists.
- The capture agent is a purpose-built Kotlin application (`wearable-adr-009`), not a Termux script. Toolchain verified on Gretchen 2026-09-22: Temurin JDK 17.0.20.1, Gradle 9.7.1, AGP 9.4.1, compileSdk 36, minSdk 31, ~1.75 GB.
- The base is Gretchen, reachable on the home LAN. Transcription runs there on CPU in batch; captures are not real-time. Bulk transcription uses a small model; `large-v3` is available on demand for flagged spans. **Because the audio is the witness, any transcript can be regenerated later at higher quality**, so model choice is not a one-shot decision.
- Working audio stays on Gretchen for a bounded window (default 30 days, ~5 GB at FR-023's default bitrate); older audio tiers to the backup target via the existing nightly restic repo, encrypted at rest.
- Household consent is obtained before Passive is used around the house (operator commitment, `wearable-adr-008` §7). The system does not verify consent.
- **Constitution exception, justified:** the phone-side capture agent cannot run as a Docker container; it runs natively on Android. The base-side receiver, transcriber and liveness recorder follow the constitution: containers with `restart: unless-stopped` and `GET /health`.
- Whether a throat mic rejects room audio sufficiently to avoid `media_playing` contamination is **unverified** and is answered cheaply by the Track A bench test.
- Transcript processing (deciding what moves from transcripts into the inbox or vault) is a separate, later feature.

## Revision history

- **2026-10-10** — Plan 7: FR-001 amended (two standing modes; Active is what the trigger does), FR-031 amended (press, then speak; ends at a second press, 1.5 s of silence after speech, or 30 s), FR-037 noted (consent governs Passive only), FR-020 list gains `MIC_UNDECLARED`.

- **2026-10-01** — FR-032 amended: barge-in (any trigger press stops a spoken response; focus released on completion or interruption). Day map, phone side designed in `2026-10-01-day-map-phone-design.md`: a hold slot (`map`, `status`, `time`), the cockpit's `/api/map` spoken after the phone's live line, a cache spoken age first, and an on-device "elaborate" window.
- **2026-10-09** — FR-037 added: Passive needs per-mic consent, empty by default (plan 5).
- **2026-09-30** — FR-001 and FR-020 amended, FR-036 added: a guard Off suspends the operator's mode and restores it when the condition lifts, disclosed in full; an operator Off stays sticky (`wearable-adr-012`, applying LMF doctrine `lmf-adr-031`).
- **2026-09-29** — FR-009 amended: a base answer over a VPN does not mean home (`wearable-adr-010`). The original wording failed open, because the phone reaches the base over WireGuard from anywhere.
- **2026-09-22** — Throat mic absorbed into Stage 0 (retires the built-in-mic-only assumption). Mic identity declared with presence detection (US4, FR-017–FR-020). Live Privacy Feed pulled in from `wearable-adr-008` item 2 (US5, FR-033–FR-035). Active pulled into scope with a PTT trigger and a fixed verb set (US6, FR-014, FR-028–FR-032). Runtime changed from Termux to a purpose-built app (`wearable-adr-009`). Storage, bitrate, tiering and transcript-index requirements added (FR-021–FR-027). Old FR-014 (Active unavailable placeholder) withdrawn.
- **2026-09-21** — Created.
