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
