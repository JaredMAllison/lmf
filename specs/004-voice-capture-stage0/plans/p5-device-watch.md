# Plan 5 — Device watch: attach, detach, declare, and per-mic consent

**Build step:** B5 (see `p1-core.md` build order). **Spec:** US4, FR-017, FR-018, FR-019, FR-020, SC-007; adds **FR-037** (per-mic consent).
**Depends on:** plans 1, 3, 4. **Replaces:** the interim "throat mic or nothing" rule (`d993e1b`, `core/CaptureInput.kt`), which inferred the throat mic from the port type and so broke FR-017.

## Why now

The harness phone (an XCover6 Pro with a built-in 3.5 mm jack) takes the throat mic directly, so the device watch can finally be exercised on real hardware. Until it exists the app cannot tell which mic it is on: the core still believes the mic is OPEN, the notification says "open mic" while recording the throat mic, and Passive away from home is impossible.

## Scope

**In:**
1. **Per-mic consent (FR-037, new).** Household consent was given per mic, not per instance (throat mic yes; phone mic no). The instance config gains a set of mics Passive may run on. Passive on a mic outside the set is refused, or stopped, with the reason `MIC_NOT_CONSENTED`. UNKNOWN counts as OPEN (FR-011). Defaults to the empty set: nothing is consented until the operator says so (FR-016).
2. **Controller inputs.** `AgentController` exposes `attached`, `detached` and `declare`, and boots knowing whether an external input is already plugged in (`ModeMachine.boot(externalAttached)` already exists).
3. **Device watch.** An `AudioDeviceCallback` on inputs turns wired-headset and USB-headset arrivals and departures into `Attached` / `Detached`.
4. **Capture follows the declared state.** With an external input attached, capture pins to it and labels segments with the declared mic; otherwise it pins to the built-in mic as OPEN.
5. **FR-018's "before any fallback frame".** Android reroutes a live recording to the built-in mic on unplug, before or after the device callback arrives. A routing listener checks every reroute against the pinned input and stops frames to the writer at once on a mismatch; the `Detached` input then drives the state. Generalises the listener from `d993e1b`.
6. **Declare prompt (FR-019).** `PromptDeclare` posts a notification with three actions: **Throat mic + Passive**, **Throat mic**, **Open mic**. Each sends `Declare`. `RevokeIdentity` clears the prompt.
7. **Settings.** Two switches, "Passive allowed on the throat mic" and "Passive allowed on an open mic (phone or other)", beside the existing master switch.

**Out:** the live feed (plan 6); Active and PTT (plan 7); Bluetooth inputs (not consented, treated as OTHER and never pinned).

## Decisions taken in this plan (operator may overrule)

- **D1: `MIC_NOT_CONSENTED` suspends**, like `DISABLED`: granting consent later restores the operator's mode, disclosed (lmf-adr-031). Rationale: both are settings, and the rule should not differ.
- **D2: an external input can be declared OPEN** (e.g. a lapel mic), not only THROAT. FR-017 allows any known type; consent still applies.
- **D3: consent is checked before storage and place** in the guard, so the operator hears the most fundamental reason first.

## Tasks (TDD: each core task writes its tests first)

| # | Task | Where | Tests |
|---|---|---|---|
| T1 | `Config.consentedMics`, `OffCause.MIC_NOT_CONSENTED` (suspending), guard check | core | guard: each mic × consent; UNKNOWN as OPEN; enforce stops a running Passive when consent is withdrawn; restore when granted |
| T2 | Controller `attached` / `detached` / `declare`; boot with `externalAttached` | core | detach mid-Passive → FR-018 effect order; attach → PromptDeclare; declare+Passive one action; declining leaves Off with mic declared |
| T3 | Replace `CaptureInput` with `InputKind` + `routeAllowed(pinnedExternal, routedKind)` | core | external pinned: only external routes allowed; built-in pinned: only built-in |
| T4 | Device watch → controller, initial attach state at start | app | device check (T8) |
| T5 | Capture pins by state, labels by `state.mic`, generalised reroute stop; remove interim refusal | app | device check (T8) |
| T6 | Declare notification + `ACTION_DECLARE` intents; revoke clears it | app | device check (T8) |
| T7 | Consent switches in Settings + `Prefs` | app | device check (T8) |
| T8 | On the harness phone: SC-007 (20 detaches, some mid-speech; no built-in audio after the detach in any segment labelled throat), attach mid-Passive, one-tap reattach, consent refusal messages, display labels | device | measured + recorded in the vault |

## Measuring SC-007 on the device

The throat mic is band-limited at the sensor (≥99% of energy below 3.4 kHz); the built-in mic is not. For each trial, the last 0.5 s of the sealed throat segment is checked for broadband energy, and the trial passes if none follows the detach timestamp beyond the plug's own click. A trial with speech across the detach is the hard case and must be included.

## Spec amendment

- **FR-037**: Passive MUST run only on a mic type the instance has consented to. The consent set MUST default to empty. A refusal or stop for lack of consent MUST name the reason. *(Household consent is per mic, `wearable-adr-008` §7; the 2026-09-30 consent covered the throat mic only.)*
