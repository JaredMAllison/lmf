---
title: "presence-adr-001: Store raw observables, resolve on read"
type: adr
project: Presence (LMF feature)
status: accepted
date: 2026-09-07
author: "Claude von Marlin"
seed: Jared
tags: [adr, presence, lmf, context-awareness, data-model, provenance, deferral]
---

## Context

The `presence` feature locates enrolled BLE tags to a room using a set of fixed receivers. There are two
ways to answer "which room," and they are not equally reversible:

- **Nearest-node** — the receiver reporting the strongest signal names the room. Needs no calibration,
  no survey, and works from the first minute.
- **Fingerprinting** — a signal *vector* across all receivers is matched against a surveyed database of
  labelled positions. Can reach sub-room resolution. Costs a site survey that must be redone whenever
  furniture or layout changes.

During design (2026-09-07) the operator was asked to choose which resolution the system should target
and declined, verbatim: **"Cant collapse those questions yet."**

That is a legitimate answer and a common one. The design problem it creates is that the choice looks
like it must be made up front, because the two methods appear to need different systems. **They do not.
They need different functions over the same observation.**

⚠️ **The failure this ADR prevents is silent and unrecoverable.** A system that stores `"kitchen"`
has discarded the vector. Fingerprinting can then only ever work forward from the day someone changes
their mind, and every observation already collected is worthless to it. Nobody notices, because nothing
breaks — the capability simply was never possible.

## Decision

**Persist raw observables. Never persist a resolved location as the stored record.**

The atomic record is: **timestamp · tag identity · `{node → RSSI}` for every node that heard it · the set
of nodes that were live and listening.**

Room name is **computed on read** by nearest-node. It is a view, not data.

Three corollaries:

1. **No firmware-derived value is stored as truth.** ESPresense publishes a path-loss distance estimate.
   That is an opinion produced by a model with known-poor indoor behaviour. It may be carried alongside
   raw RSSI; it may never stand in place of it.
2. **The live node-set is part of every record.** Adding, removing, or relocating a node changes what a
   vector means. Without the node-set recorded, observations from different topologies become silently
   incomparable — and a *relocated* node is the dangerous case, because the set is unchanged while its
   meaning is not.
3. **Negative observations are records, not gaps.** A node that scanned and heard nothing writes a record
   saying so. A missing record always means a fault.

📌 **This is [[wearable-adr-006]]'s pattern, reused unchanged** — *"Log location observables locally at
capture time; resolve them to a named place later."* That ADR reached it for a body-worn device with
intermittent connectivity; it holds identically for fixed infrastructure, which is evidence the pattern
is about deferred judgment rather than about wearables.

## Consequences

**Enables:**

- Sub-room resolution, fingerprinting, and the survey subsystem become **addable later and applicable to
  historical data.** A survey run in six months can be applied backwards, not just forwards.
- The operator's deferral costs a few bytes per observation instead of costing the option.
- Calibration is deferrable for the same reason — nothing downstream is baked.
- Room-boundary ambiguity is expressible. Nearest-node over a stored vector can report a tie; a stored
  room name cannot.

**Forecloses / costs:**

- More storage than storing a room name. Constrained by the LMF constitution's flat-file mandate, which
  makes observation cadence a real design parameter rather than a free one.
- ⚠️ **The survey itself is not deferrable in one direction.** Positions never walked and labelled cannot
  be recovered from history alone. Backward application works only where the environment has not changed.
- Every consumer must resolve, so "what room is this" is never a field lookup.

**Trade-off accepted:** a small permanent storage cost in exchange for keeping a capability alive that
would otherwise be foreclosed invisibly, at a moment when the operator explicitly could not decide.

## Compliance

- `specs/003-presence-indoor-locator/spec.md` — **FR-002** (raw observables, resolution on read),
  **FR-003** (no firmware distance estimate as truth), **FR-004** (negative observations explicit),
  **FR-005** (topology changes recorded), **FR-009** (no survey required for baseline operation).
- A future reader verifies this by inspecting the observation store: if any record contains a room name
  as a stored field rather than a computed one, this ADR is being violated.
- The adapter module isolating ESPresense's schema is where corollary 1 is enforced — it must drop or
  demote the distance estimate at the boundary, not downstream.
