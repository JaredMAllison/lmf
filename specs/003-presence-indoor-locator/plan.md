# Implementation Plan: Presence — Indoor Room-Level Locator

**Branch**: `003-presence-indoor-locator` | **Date**: 2026-09-07 | **Spec**: [spec.md](./spec.md)
**Input**: `specs/003-presence-indoor-locator/spec.md`

## Summary

A Python service on Ivy subscribes to an MQTT broker, receives BLE observations from fixed ESP32 nodes,
filters against an enrolment list, and appends raw observation records to daily JSONL files. Room names
are computed on read, never stored (`presence-adr-001`). Node liveness comes from MQTT Last Will plus
heartbeats, so every gap in the record is typed by cause.

🔑 **The entire service is buildable and testable before any hardware is purchased.** A simulated node
publisher against a local broker exercises every requirement except real RF behaviour. This deliberately
inverts the usual order: **validate the software, then spend the money.** Only SC-006 (room accuracy)
and the RF separability of this specific house require physical nodes.

## Technical Context

**Language/Version**: Python 3.11+
**Primary Dependencies**: `paho-mqtt` (broker client, Last Will support), `fastapi` + `uvicorn` (read API and the constitutionally required health endpoint). No database driver, by constitutional mandate.
**Storage**: Append-only JSONL, one file per UTC day, on a bind-mounted host path on Ivy. No database.
**Testing**: `pytest`. Resolution logic is pure functions over observation records and is tested without a broker; ingest is tested against a local Mosquitto with a simulated node publisher.
**Target Platform**: Docker on Ubuntu (Ivy, `192.0.2.23`), `restart: unless-stopped`. Node firmware is stock ESPresense and is **not** code this repo owns.
**Project Type**: Single Python service plus a hardware/firmware configuration surface.
**Performance Goals**: Non-demanding by design — 5–8 nodes, ~23k records/day at a 30s keepalive. Correctness and gap-typing matter; throughput does not.
**Constraints**: Must survive Ivy's 05:00 daily service-updater restart without losing gap accounting. Must run entirely offline. Must not write into the operator's vault (FR-022).
**Scale/Scope**: One household. 5–8 nodes, 1–3 tags, 1 enrolled subject at launch.

## Constitution Check

*Re-checked after design. Full principle-by-principle table is in the spec.*

| Gate | Status |
|---|---|
| Local Sovereignty — no cloud, no metered dependency | ✅ |
| Portability — no LLM, no vendor lock | ✅ |
| Docker with `restart: unless-stopped`, no systemd | ✅ Ivy chosen partly to satisfy this; SteamOS's immutable rootfs was the reason it lost |
| Flat-file storage, no SQL/Redis/external store | ✅ JSONL. Constrains cadence, which is why cadence is a declared parameter |
| `GET /health` → `{"status": "ok"}` | ✅ FR-015 |
| No message queues without justification | ⚠️ **Waiver granted** — see Complexity Tracking |
| Identity Is Opt-In, Not Default | ✅ `presence-adr-002`, enforced physically |

**Gate result: PASS**, with one recorded and operator-approved waiver.

## Phase 0 — Research

🔴 **One question can invalidate a requirement and is the headline risk.**

**R-001 — Does ESPresense publish raw RSSI, or only its derived distance?**
FR-003 forbids storing a path-loss distance estimate as truth, and `presence-adr-001` makes raw RSSI the
atomic datum. 🗣️ Belief, not knowledge: ESPresense's device payload is understood to carry `rssi`
alongside `distance`. **This must be verified against a real broker before anything is built.** If it
publishes distance only, stock firmware cannot satisfy FR-003 and the choice becomes: accept a
constitutional-grade compromise to the data model, or write custom firmware immediately rather than later.
That flips the effort estimate substantially, so it is resolved first.

**R-002 — ESPresense MQTT topic and payload schema**, exactly, including the Last Will topic and its
retained-message behaviour. This is the entire input contract for `adapter.py`.

**R-003 — Is Docker installed on Ivy, and what does the 05:00 updater actually restart?**
Currently *attested by the co-administrator, relayed, not witnessed*. ⚠️ **FR-026 applies here** — the co-administrator is notified
before Ivy is touched, and this question is a natural thing to ask him at the same time.

**R-004 — Tag procurement.** Confirm programmable iBeacon/Eddystone tags with settable fixed identifiers
**and TLM battery frames** at the expected price. TLM is a purchase criterion because FR-013 depends on it.

**R-005 — Mosquitto Last Will configuration** — the exact client-side settings that give FR-010 immediate
node-down detection without polling.

**Output**: `research.md`. **R-001 gates everything else.**

## Phase 1 — Design artifacts

- **`data-model.md`** — Observation, NodeHealth, Gap, TopologyChange, Enrolment, HostingAgreement. JSONL
  record shapes with an explicit `schema_version`, since `presence-adr-001` commits to retaining raw
  records indefinitely and they will outlive the first schema.
- **`contracts/`** — the MQTT input contract (what a node must publish), and the HTTP read API:
  `GET /health`, `GET /locate/{tag}`, `GET /health-view?from=&to=`.
  ⚠️ **`/locate` must return observation age and a monitored-space qualifier. It must be structurally
  impossible for it to return a bare room name** (FR-007) or to assert absence from the house (FR-024).
  That constraint belongs in the contract, not in a docstring.
- **`quickstart.md`** — bring up broker plus service plus **simulated node publisher** with no hardware.
  This is what makes the build-before-buy sequencing real rather than aspirational.

## Project Structure

### Documentation (this feature)

```text
specs/003-presence-indoor-locator/
├── spec.md              # complete
├── plan.md              # this file
├── research.md          # Phase 0
├── data-model.md        # Phase 1
├── quickstart.md        # Phase 1
├── contracts/           # Phase 1
└── tasks.md             # Phase 2 — NOT created here
```

⚠️ ADRs deliberately live at `features/presence/adrs/` per `lmf-adr-026`, not here. See
`features/presence/README.md`.

### Source Code

```text
features/presence/
├── README.md
├── adrs/
├── adapter.py        # ESPresense topic/payload -> Observation. THE ONLY MODULE THAT KNOWS ESPRESENSE.
├── ingest.py         # MQTT subscription, Last Will handling, wiring
├── enrolment.py      # loads the enrolment list and the monitored-room list
├── resolve.py        # nearest-node, tie/ambiguity margin. PURE FUNCTIONS, NO I/O.
├── health.py         # node liveness, heartbeat timeout, gap markers on startup
├── store.py          # JSONL append and range read. I/O ONLY, NO LOGIC.
├── api.py            # FastAPI: /health, /locate/{tag}, /health-view
├── config.py
├── Dockerfile
├── compose.yaml
└── tests/
```

**Structure Decision**: Flat modules plus `tests/`, matching the existing `features/feature_manager/`
layout rather than inventing a `src/` convention this repo does not use.

**Three boundaries are load-bearing rather than stylistic:**

1. **`adapter.py` is the only file that knows ESPresense exists.** When the firmware's schema changes, or
   R-001 forces custom firmware, exactly one file moves.
2. **`resolve.py` is pure.** Nearest-node and tie-breaking are functions over a record — no broker, no
   filesystem, no clock. This is where SC-006 and FR-008 are tested, and it needs no hardware to test.
3. **`store.py` performs I/O and holds no logic.** Room names must not be computable inside it; that is
   the boundary that mechanically enforces `presence-adr-001`.

## Build order

Sliced by user story so each stage is independently demonstrable.

| Stage | Delivers | Testable without hardware? |
|---|---|---|
| **0** | R-001 answered | Yes — one broker, one node, or a payload sample |
| **1 (US1, P1)** | `adapter` + `enrolment` + `store` + `resolve` + `/locate` | ✅ Yes, via simulated publisher — **this is the viable MVP** |
| **2 (US2, P2)** | `health`, Last Will, heartbeats, gap markers, `/health-view` | ✅ Yes — kill the simulator to test node-down |
| **3 (US3, P3)** | Second-subject enrolment | ✅ Yes — 📌 **nearly free**, since enrolment already exists for stage 1's filter; US3 is data, not code |
| **4** | Hardware deployment on Ivy, real nodes | ❌ No — requires purchase and FR-026 notification |

📌 **Stages 0–3 cost nothing but time.** The money is only committed at stage 4, after the software is
proven.

## Complexity Tracking

| Violation | Why Needed | Simpler Alternative Rejected Because |
|---|---|---|
| **MQTT message queue** — constitution mandates HTTP REST and forbids queues without explicit approval. **Waiver granted by operator 2026-09-07.** | Constrained ESP32 nodes speak MQTT natively; the existing firmware speaks nothing else. **Last Will and Testament has no HTTP equivalent** — FR-010's poll-free node-down detection is a broker guarantee. | REST polling is *strictly* worse here: slower to detect, more traffic, and it **fails silently in exactly the case it exists to catch** — a node that dies between polls is indistinguishable from a quiet one until the next cycle. |
| **Two documentation homes** — spec under `specs/`, ADRs under `features/presence/adrs/` | spec-kit owns `specs/NNN-name/`; `lmf-adr-026` owns `features/<feature>/adrs/`. Both conventions are correct and they disagree. | Duplicating either would violate `lmf-adr-026`'s one-canonical-file rule, and duplicates drift — the exact failure that produced 25 duplicate ADRs in the Marlin vault. A pointer file is the cheaper honest answer. |

## Risks

- 🔴 **R-001 unresolved** — could force custom firmware into stage 1 and change the effort profile materially.
- ⚠️ **RF separability of this house is unmeasured.** SC-006's 90% target is a target, not a prediction. Adjacent rooms sharing a wall are where it will fail first, and no software change fixes a house that does not separate.
- ⚠️ **Ivy is shared and co-administered.** FR-026 is a social dependency on the critical path, not a technical one, and it cannot be worked around by writing better code.
- ⚠️ **A relocated node silently poisons comparability.** FR-005 records topology changes, but nothing *detects* an undeclared physical move. This is a discipline dependency and should be treated as a known weakness rather than a solved problem.
