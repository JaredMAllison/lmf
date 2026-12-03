# Voice capture

Body-worn voice capture for an LMF instance: declared modes (Off, Passive, Active), a guard that only
ever lowers the mode, declared mic identity, local-first audio, and transcription on the base.

- **Spec:** `specs/004-voice-capture-stage0/spec.md`
- **Governing decisions:** `wearable-adr-001`, `-002`, `-003`, `-008`, `-009`, `-010`; `marlin-adr-005`, `-040`, `-049`, `-067`
- **Plans:** `specs/004-voice-capture-stage0/plans/` (`p1-core.md`, `p2-base.md`, …)

## Layout

| Path | What | Runs on |
|---|---|---|
| `android/core/` | The pure core: modes, guard, home tracking, mic declaration, the frame tee. No Android code. | Any JVM, tests on the build host |
| `android/app/` | The Android capture agent (plan 3 onward) | The phone |
| `base/` | Receiver, transcriber, transcript store, liveness recorder | The base, in Docker |

## Build and test

The toolchain is home-directory only (`wearable-adr-009`):

```
JAVA_HOME=$HOME/.local/opt/jdk-17.0.20.1+1 $HOME/.local/opt/gradle-9.7.1/bin/gradle -p features/voice-capture/android :core:test
cd features/voice-capture/base && ~/.venvs/whisper/bin/python -m unittest discover -s tests -t .
```

The base tests need a Python with `faster-whisper`, `av` and `numpy` (`requirements.txt`). They never load a model.

## The day map (phone)

The side-button hold, or the **Say** quick-settings tile, runs the Quickhack in the hold slot (Settings: `map`, `status` or `time`). `map` speaks the phone's live line, then the cockpit's `/api/map` brief. A press while speaking stops it. After a brief, saying "elaborate" within about 4 seconds gets the verbose map (on-device recognition, mic permission required).

To make the hold work: Settings → Apps → Default apps → Digital assistant app → **Voice capture**, then Side button → Press and hold → Digital assistant. Cockpit URL and login go in the app's Settings, or by `adb run-as lmf.voice.app` into `shared_prefs/voice.xml`, never through chat.

Design: `specs/004-voice-capture-stage0/2026-10-01-day-map-phone-design.md`.

## The base

A standard-library HTTP service on port 7840. Everything except `/health` needs `Authorization: Bearer <token>`,
because the LAN is reachable over WireGuard from anywhere (`wearable-adr-010`).

| Route | Purpose |
|---|---|
| `GET /health` | `{"status": "ok"}`; the phone's home probe |
| `PUT /segments/<id>/audio` | Opus bytes, header `X-Sha256` |
| `PUT /segments/<id>/meta` | Segment metadata JSON (contract: `base/voice_base/segments.py`) |
| `GET /segments/<id>` | `{"received": true}` once audio and metadata match; the phone deletes its copy only then (FR-006) |
| `POST /liveness` | `{"agent", "mode"}`, recorded on the base's clock |
| `GET /liveness/gaps?since_ms=&threshold_ms=` | Gaps up to now, and whether the agent is lapsed right now |
| `GET /status` | The transcription worker's last good pass and last error. `/health` deliberately ignores the worker, because it is the phone's home probe |

Data lives under one root outside the vault (FR-008): `audio/YYYY/MM/DD/<id>.opus` and `.json`,
`transcripts/YYYY/MM/DD/<id>.md`, `errors/`, `liveness/`. Transcripts are Markdown with provenance frontmatter,
meant for **their own** index, separate from the vault's. Nothing is written to any inbox (FR-007).

⚠️ **Never expose voice transcripts to a hosted model**, including as an MCP server in a Claude Code session: that
sends them to a third party, which FR-015 forbids. Only local consumers may index or read them.

Robustness: stalled uploads time out after 60 s; temp files left by a crash are swept at startup; a segment that
crashes the process is recorded under `errors/` on the next start rather than retried forever; directories are
fsynced so a receipt survives power loss.

⚠️ **If the data root is inside a Syncthing folder, exclude it** (on Marlin, `~/Documents/vault` is one: add `voice`
to `~/Documents/vault/.stignore`). Otherwise adding any peer replicates raw audio and transcripts unencrypted (FR-015).

**Segments from the phone (plan 4):** 5-minute Opus segments are written to the app's `filesDir/segments/` and
deleted there only after `GET /segments/<id>` returns `received: true`. The metadata contract is locked by
`specs/004-voice-capture-stage0/contracts/segment-meta.example.json`, which both sides' tests check.

**Transcript confidence (plan 4b):** each entry records `confidence_median`, `confidence_threshold` and
`low_confidence_lines`. Lines under the threshold read `[mm:ss low]`. Whispered speech comes back as fluent invented
text, so consumers must treat `low` lines as unreliable. The threshold (−0.6) is provisional.

**Tiering (plan 4b, FR-027):** host-run, never in the container, because it needs the backup repository's credentials.

```
# preview: lists what would be tiered, changes nothing
RESTIC_REPOSITORY=... RESTIC_PASSWORD_FILE=... python3 -m voice_base.tiering --data ~/Documents/vault/voice --host gretchen
# archive to a voice-archive snapshot, verify, then remove the local .opus
... --apply
```

Run it from `base/`. The repository must be **stated and remote** (`sftp:` and similar); a local path is refused unless
`--allow-local` is given, so a stale shell variable can't receive the only copy. Before deleting, every archived file is
**read back** (`restic dump`) and must match the segment's recorded sha256. Each `tiered/<id>.json` records the snapshot
and the repository id. Archive snapshots are tagged `voice-archive`, so `restic forget --tag automated` never selects
them. ⚠️ **Any `forget` without a tag filter must add `--keep-tag voice-archive`**, or it will age the archive out. Metadata and transcripts stay on the base; `tiered/<id>.json` names the
snapshot. Restore a file with `restic dump <snapshot> <path>`. **It is not scheduled;** deciding when to run it is an
operator decision.

Deploy with `base/compose.snippet.yml`. Configuration is environment only: `VOICE_BASE_DATA`, `VOICE_BASE_TOKEN_FILE`,
`VOICE_BASE_PORT`, `VOICE_BASE_MODEL`, `VOICE_BASE_POLL_S`.

## Safety properties the core guarantees

1. Only an operator action raises the mode. The guard and a detach only lower it.
2. Every step ends with a guard check, so no mode runs under conditions that forbid it.
3. Off is sticky: restored conditions never resume recording.
4. On detach: stop, seal, revoke, Off, announce, in that order.
5. The file writer sees every frame; the live feed may lose frames, never the writer.
6. Home means the base answered over a non-VPN route (`wearable-adr-010`).

These are checked over every three-step input sequence and 20,000 random thirty-step sequences
(`ModeMachineInvariantTest`).
