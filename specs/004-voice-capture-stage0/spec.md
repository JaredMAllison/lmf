# Feature Specification: Voice Capture — Stage 0 (declared modes, passive keep-all, guarded)

**Feature Branch**: `004-voice-capture-stage0`
**Created**: 2026-09-21
**Status**: Draft
**Input**: Operator description: "Stage 0 on the A16: two modes, active and passive, and off. Active has a listener and can execute commands. Passive just logs. Easy toggle, ideally bound to a button on the phone edge. Passive with an open mic only works on my home network; passive can work away from home with the throat mic, as long as I can toggle it off if somebody starts to talk to me. We will get consent before wearing it around the house."

**Governing decisions**: `wearable-adr-001` (local-first capture, accepted) · `wearable-adr-002` (provenance ladder, accepted) · `wearable-adr-003` (failover is a legible mode, accepted) · `wearable-adr-008` (three declared modes, passive keep-all, **proposed**) · `marlin-adr-005` (mode is operator-declared) · `marlin-adr-049` (voice is an LMF feature). Project: Marlin `Projects/wearable-marlin-terminal.md`, Stage 0.

**Scope**: Off and Passive, the mode guard, local capture, sync to the base, and transcription into a transcript store (not the inbox). **Active mode is out of scope for Stage 0.** It is specified in wearable-adr-008 but needs a command runtime that does not yet exist; Stage 0 only reserves its place in the mode control.

## User Scenarios & Testing *(mandatory)*

### User Story 1 — Passive capture lands in the vault without touching anything (Priority: P1)

The operator sets the phone to Passive at home and goes about his day, thinking aloud. Hours later, what he said is in the **transcript store** as text, marked voice-origin and linked to the original audio. He did nothing after choosing the mode.

Transcripts do **not** go straight to the inbox. Passive keep-all produces hours of text a day, and the inbox is the operator's verbatim capture buffer. Moving material from transcripts to the inbox or vault is a separate processing step, out of scope for Stage 0 (operator, 2026-09-21).

**Why this priority**: This is the core loop of the whole wearable project: *speak, and have it land in the vault, transcribed, without touching anything.* It is also the cognitive support the operator names as the reason for passive keep-all: he cannot reliably decide in the moment what to keep.

**Independent Test**: Set Passive at home, speak several distinct sentences over an hour, leave the phone alone, then check the transcript store on the base and the audio archive.

**Acceptance Scenarios**:

1. **Given** the phone is in Passive at home with the built-in mic, **When** the operator speaks and then leaves the phone alone, **Then** the speech appears in the transcript store as text marked voice-origin, each entry linked to its audio by id, and **nothing is written to the inbox**.
2. **Given** audio has been captured, **When** the base is unreachable, **Then** capture continues, audio is kept on the phone, and it syncs when the base is reachable again, with nothing lost.
3. **Given** audio has been transcribed, **When** the operator opens the linked audio, **Then** it plays the exact utterance behind the transcript. The audio is the witness; the transcript is derived.

---

### User Story 2 — One easy toggle between Off and Passive (Priority: P1)

The operator changes mode with a single action, ideally the phone's side button, and can always see which mode he is in.

**Why this priority**: Off is how he stops recording when a conversation starts. If switching takes more than one action, it will not happen in time, and the consequence is legal exposure (ORS 165.540), not just a missed capture.

**Independent Test**: From each mode, switch to the other with one action, and confirm that the displayed mode and the actual recording state match every time.

**Acceptance Scenarios**:

1. **Given** Passive, **When** the operator performs the toggle action, **Then** recording stops within 2 seconds and the mode shows Off.
2. **Given** Off, **When** the operator performs the toggle action, **Then** the mode shows Passive if the guard allows it; otherwise it stays Off and says why.
3. **Given** any mode, **When** the operator glances at the phone, **Then** the current mode is visible without unlocking or opening an app.

---

### User Story 3 — The guard lowers the mode, never raises it, and always says so (Priority: P1)

If the operator leaves home in Passive with the open mic, the system drops to Off and tells him. It never switches into Passive by itself.

**Why this priority**: This implements the legal and consent line in wearable-adr-008. An open mic recording in public without notice is a Class A misdemeanour in Oregon. A silent downgrade would break the operator's trust that the mode shown is the mode running (wearable-adr-003).

**Independent Test**: Set Passive at home on the built-in mic, make the base unreachable (leave the house, or take the base offline), and check that the mode drops to Off with an announcement. Restore reachability and check that the mode stays Off.

**Acceptance Scenarios**:

1. **Given** Passive on the open mic, **When** the base stops answering on the home network, **Then** within 60 seconds recording stops, the mode becomes Off, and a notification states the reason.
2. **Given** a guard-forced Off, **When** home reachability returns, **Then** the mode stays Off until the operator changes it.
3. **Given** the mic type cannot be determined, **When** the operator selects Passive away from home, **Then** it is refused, because an unknown mic is treated as an open mic.

---

### User Story 4 — The capture keeps running through Samsung background limits (Priority: P2)

The capture agent survives a full day and an overnight idle on the Galaxy A16 without being killed by battery management, and if it does die, the operator is told.

**Why this priority**: The project names Samsung's background-killing as the largest software risk. Stage 0 exists to answer it on hardware already owned, before $258 goes on a dedicated phone.

**Independent Test**: Leave the agent running 8 hours, including screen-off and idle periods, then read the liveness record on the base for gaps.

**Acceptance Scenarios**:

1. **Given** the agent is running, **When** 8 hours pass including screen-off idle, **Then** the base's liveness record shows no gap longer than 5 minutes.
2. **Given** the agent stops unexpectedly, **When** its liveness signal lapses, **Then** the base records the lapse and the operator is notified on his next contact with the system. The failure is visible, not silent.

---

### User Story 5 — Active mode placeholder (Priority: P3)

The mode control offers Active, but selecting it says it is not yet available and falls back to the previous mode. This keeps the three-mode model visible from day one without building command execution.

**Acceptance Scenarios**:

1. **Given** any mode, **When** the operator selects Active, **Then** the system states Active is not available in Stage 0 and remains in the prior mode.

### Edge Cases

- The phone storage fills up: capture stops with an announcement, and synced audio can be cleared.
- The base is up but transcription is behind: audio still syncs; transcripts arrive late and in order.
- A sync is interrupted mid-file: no partial file is transcribed or duplicated.
- The phone reboots: the agent does not start in Passive on its own. After a reboot the mode is Off until the operator sets it (the never-raise rule).
- A toggle is pressed during a guard-forced downgrade: the guard's Off wins, and the reason is shown.
- The disclosure phrase: in Stage 0 it is ordinary speech and is captured like anything else. No recognition.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: The system MUST offer three modes (Off, Passive, Active) chosen only by the operator. It MUST never enter Passive or Active on its own.
- **FR-002**: The system MUST allow switching between Off and Passive with one operator action. The phone's side button is preferred; if it cannot be bound without paid software, a home-screen widget or quick-settings tile is an acceptable Stage 0 substitute (operator, 2026-09-21).
- **FR-003**: The current mode MUST be visible without unlocking the phone or opening an app.
- **FR-004**: In Passive, the system MUST keep all captured audio. It MUST NOT depend on the operator declaring what to keep.
- **FR-005**: Audio MUST be saved on the phone at capture time, before any network activity, and MUST survive loss of connectivity (wearable-adr-001).
- **FR-006**: Audio MUST sync to the base when the base is reachable, and MUST NOT be removed from the phone until the base has confirmed receipt.
- **FR-007**: The base MUST transcribe synced audio into a **transcript store separate from the inbox**. Each entry is marked voice-origin and derived, and is linked to its audio by a stable id (wearable-adr-002). Stage 0 MUST NOT write to the inbox.
- **FR-008**: Audio MUST be stored outside the vault; the vault holds text and the id only (wearable-adr-002 §3).
- **FR-009**: "At home" MUST mean the base answers on the home network, not merely that a known Wi-Fi network is connected.
- **FR-010**: Passive with an open or unidentified mic MUST be allowed only at home. When that condition fails, the system MUST drop to Off within 60 seconds and announce the reason.
- **FR-011**: The system MUST treat an unidentified mic as an open mic.
- **FR-012**: After any restart, the mode MUST be Off until the operator sets it.
- **FR-013**: The capture agent MUST emit a liveness signal the base records, and a lapse MUST be surfaced to the operator.
- **FR-014**: Selecting Active MUST report that it is unavailable in Stage 0 and leave the mode unchanged.
- **FR-015**: Nothing captured in Passive may leave the operator's own machines (phone, base, backup). No third-party transcription or storage.
- **FR-016**: The feature MUST ship disabled by default, with Passive enabled per instance in configuration (LMF Covenant, consent-first; wearable-adr-008 §8).

### Key Entities

- **Mode**: Off, Passive or Active; who set it (operator or guard) and why; when.
- **Capture segment**: a contiguous stretch of audio. Id, start and end time, mic type (open, throat or unknown), mode at capture, sync state.
- **Transcript entry**: the text derived from one segment. Segment id, transcription model, time transcribed, provenance marker (derived).
- **Liveness record**: timestamped signals from the capture agent, used to find gaps.
- **Guard event**: a forced downgrade. Time, prior mode, cause (away from home / unknown mic / storage).

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: Words spoken in Passive at home appear in the transcript store with no operator action after mode selection, and 100% of synced segments get a transcript entry.
- **SC-002**: Zero audio segments are lost across a disconnect / reconnect cycle.
- **SC-003**: The toggle changes mode in one action, and the displayed mode matches the actual recording state in 100% of trials.
- **SC-004**: Leaving home in Passive on the open mic results in Off within 60 seconds, announced, in 100% of trials.
- **SC-005**: The capture agent runs 8 hours on the A16, including idle, with no liveness gap over 5 minutes. **This is the Stage 0 pass criterion for the Samsung background-limit risk.** A fail is also a valid result: it moves the dedicated-phone decision earlier.
- **SC-006**: The operator judges the transcripts **useful** to him. This is not an accuracy score; it is his own judgement, and the assumption the whole project rests on.

## Assumptions

- The phone is the operator's Galaxy A16. Capture tooling is installed from F-Droid by the operator by hand (Termux, Termux:API, Termux:Widget). Stage 0 uses the **built-in mic only**, so every Stage 0 capture counts as open-mic and **Passive is home-only in Stage 0.** Throat-mic rules become testable at Stage 1.
- The base is Gretchen, reachable on the home LAN. Transcription runs there on CPU in batch; captures are not real-time.
- Household consent is obtained before Passive is used around the house (operator commitment, wearable-adr-008 §7). The system does not verify consent.
- **Constitution exception, justified:** the phone-side capture agent cannot run as a Docker container; it runs natively on Android. The base-side receiver and transcriber follow the constitution: a container with `restart: unless-stopped` and `GET /health`.
- Retention defaults to archive-all (wearable-adr-002 §4). Bulk-volume transcription strategy is deferred beyond Stage 0; 8-hour test volumes are within Gretchen's batch capacity.
- **Transcript processing** (deciding what moves from transcripts into the inbox or vault) is a separate, later feature.
- Active mode, the disclosure phrase's recognition, throat-mic detection, location tagging (wearable-adr-006) and connectivity tiers beyond home Wi-Fi are out of scope.
