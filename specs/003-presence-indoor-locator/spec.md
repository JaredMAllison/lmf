# Feature Specification: Presence — Indoor Room-Level Locator

**Feature Branch**: `003-presence-indoor-locator`
**Created**: 2026-09-07
**Status**: Draft
**Layer**: First implementation of the `Context awareness` universal layer (`features/_index.md`)
**Input**: Operator brainstorming session, 2026-09-07. Design agreed across four sections; prior-art sweep run before first design sentence per instance doctrine.

---

## Summary

Fixed radio infrastructure that answers **"which room is this object in?"** for a small set of explicitly enrolled BLE tags, and records enough about its own health that "we don't know" is always distinguishable from "it isn't here."

The system stores **raw observables** and resolves them to room names on read. It does not infer operator state of any kind.

---

## User Scenarios & Testing *(mandatory)*

### User Story 1 — Find a lost object in the house (Priority: P1)

The operator cannot find his phone. He asks the system, and it names the room the phone is in. This works whether the phone is powered, asleep, or completely dead, because the thing being tracked is a battery-powered tag in the phone case rather than the phone's own radios.

**Why this priority**: This is the originating use case and the whole system is viable with only this. The operator's phone has been missing since approximately 2026-08-25. For an operator whose working memory is the deficit the exobrain exists to offset, "where did I put it" is a recurring, high-cost failure that no amount of remembering fixes.

**Independent Test**: Enrol one tag, place it in a known room with the phone powered off, query the system, and confirm it names the correct room. Delivers the entire primary value with one tag and no other user story implemented.

**Acceptance Scenarios**:

1. **Given** one enrolled tag at rest in the kitchen and all nodes healthy, **When** the operator queries the tag's location, **Then** the system reports `kitchen` and the time of the most recent observation.
2. **Given** the tag's host phone is powered off, **When** the operator queries, **Then** the result is unchanged — the tag advertises independently of the phone.
3. **Given** the tag has not been heard by any node for a period while all nodes are confirmed healthy, **When** the operator queries, **Then** the system reports *not heard in monitored space* rather than a stale room name. ⚠️ It MUST NOT report *not in the house* — coverage is partial by design (FR-024).
4. **Given** the tag was last heard 40 minutes ago, **When** the operator queries, **Then** the answer carries its observation age — never a bare room name implying currency it does not have.

---

### User Story 2 — Distinguish the four kinds of silence (Priority: P2)

When the system has no reading for a tag, the operator can determine *why*: a node was down, the hub was down, the tag's battery died, or the tag genuinely was not in the house.

**Why this priority**: Without it, every gap is permanently ambiguous and no absence-detection capability can ever be built on this data — not because the analysis is hard, but because the evidence was never recorded. The data required is impossible to reconstruct retroactively, so it must exist from the first day even though the consuming feature does not yet exist and its shape is deliberately undecided.

**Independent Test**: Unplug one node and confirm the health view marks that node down for exactly the interval it was unplugged, and that observations during that window record a reduced node-set rather than silently omitting it.

**Acceptance Scenarios**:

1. **Given** a node loses power, **When** its broker connection drops, **Then** the system records that node as down from the moment of disconnection, without polling.
2. **Given** a node is connected but has stopped scanning, **When** its heartbeat interval elapses without a heartbeat, **Then** the system records it as unhealthy and distinguishes this from a clean disconnection.
3. **Given** all nodes are healthy and none hears any enrolled tag, **When** the interval passes, **Then** the system records a **positive statement of absence** — not an empty log.
4. **Given** the hub was offline for three hours, **When** it restarts, **Then** it writes a gap marker covering that interval, and no query reports a confident answer spanning it.
5. **Given** a tag reports battery telemetry, **When** its level crosses a low threshold, **Then** the health view surfaces it before the tag goes silent.

---

### User Story 3 — A second person opts in (Priority: P3)

A housemate chooses to be locatable. They accept a tag and are enrolled. Another housemate declines, keeps no tag, and is not locatable by the system at all.

**Why this priority**: The operator is the only enrolled subject at launch, and every node in a resident's private room is there because that resident agreed to host it, in a consensus-governed household. Opt-in must be a structural property from the start rather than a later feature, because retrofitting consent into a system that already tracks people is not a migration — it is an apology.

**Independent Test**: Add one enrolment row and hand over a tag; confirm the new tag resolves. Remove the row; confirm it stops resolving. No code changes in either direction.

**Acceptance Scenarios**:

1. **Given** a person holding no enrolled tag, **When** they move through every room in the house, **Then** the system produces no record locating them.
2. **Given** a person accepts a tag and is added to the enrolment list, **When** they carry it, **Then** they resolve exactly as the operator does.
3. **Given** an enrolled person places their tag in a drawer, **When** they move around the house, **Then** the system locates the drawer and makes no claim about the person.

---

### Edge Cases

- **Tag heard by zero nodes while every node is healthy** → reported as *not heard in monitored space*, and recorded as a positive absence observation. 🔴 **This is the system's most dangerous false answer**: an unmonitored room is indistinguishable from an absent tag. See FR-024.
- **Tag heard equally by two adjacent nodes** → the room is reported with the tie disclosed rather than silently broken. A coin-flip room name is worse than an honest ambiguity.
- **A node is added, removed, or relocated** → observations record the live node-set, so vectors from different node topologies are never compared as though equivalent. ⚠️ A *relocated* node is the dangerous case: the node-set is unchanged but its meaning is not. Relocation must be recorded as a topology change.
- **The hub is down** → gap marker on restart; queries spanning the gap report the gap.
- **Tag separated from its host object** → the system tracks the tag. A phone removed from its case is no longer tracked, and the system cannot detect this. Documented limitation, not a bug.
- **Two tags advertising the same identifier** → rejected at enrolment; identifiers must be unique.
- **A tag is heard from outside the house** (neighbour, street) → weak readings from a single edge node must not resolve to that node's room with false confidence.

---

## Consent Model

🔑 **Consent has two independent axes, and neither implies the other.** This is the feature's most distinctive property and the reason it can exist in a shared house at all.

| Axis | Opt-in mechanism | What declining means |
|---|---|---|
| **Being located** | Accepting and carrying a tag | You are not locatable. No configuration can enrol you; the system cannot track a tag you do not hold. |
| **Hosting coverage** | Agreeing to a receiver in your room | Your room is not monitored. Nothing observes it, and the system must say so rather than infer absence. |

**The axes are fully independent.** A resident may host a node and carry no tag — contributing coverage while remaining untracked. Another may carry a tag and host nothing. The operator himself is the only person for whom both are currently true.

⚠️ **The cost of this model is honest and permanent: coverage is partial.** A system that only monitors consenting rooms can never say *"the tag is not in the house"* — only *"the tag was not heard anywhere it is permitted to listen."* FR-024 makes that distinction mandatory in every answer, because collapsing it would convert a consent boundary into a false negative, and the false negative would be invisible.

---

## Requirements *(mandatory)*

### Functional Requirements

**Observation and storage**

- **FR-001**: System MUST record, for each observation: timestamp, tag identity, the RSSI reported by every node that heard it, and the set of nodes that were live and listening at that moment.
- **FR-002**: System MUST persist **raw observables** and MUST NOT persist a resolved room name as the stored record. Room resolution is computed on read.
- **FR-003**: System MUST NOT store any firmware-supplied distance estimate as authoritative. Path-loss-derived distance is an opinion, not an observation; it may be carried alongside raw RSSI but never in its place.
- **FR-004**: System MUST record negative observations explicitly. A node that scanned and heard nothing MUST produce a record saying so. A missing record MUST always mean a fault, never an absence.
- **FR-005**: System MUST record topology changes — nodes added, removed, or physically relocated — so that observations from different topologies are never silently compared.

**Resolution**

- **FR-006**: System MUST resolve a tag to a room name using nearest-node on read.
- **FR-007**: System MUST return the age of the observation with every location answer, and MUST NOT return a bare room name.
- **FR-008**: System MUST report ambiguity rather than resolving it arbitrarily when two or more nodes are within a configured margin.
- **FR-009**: System MUST NOT require a site survey, fingerprint database, or calibration step to satisfy FR-006.

**Health**

- **FR-010**: System MUST detect node disconnection without polling, via the broker's own last-will mechanism.
- **FR-011**: Nodes MUST emit a periodic heartbeat independent of whether they observed anything, so that a connected-but-wedged node is distinguishable from a healthy quiet one.
- **FR-012**: System MUST record its own downtime as an explicit gap on restart.
- **FR-013**: System MUST surface tag battery telemetry where the tag supplies it.
- **FR-014**: System MUST expose a health view over any time window reporting which nodes were live, which tags were heard, and every gap typed by cause.
- **FR-015**: System MUST expose `GET /health` returning `{"status": "ok"}` per the constitution's service requirement.

**Enrolment and consent**

- **FR-016**: System MUST locate only explicitly enrolled tag identities.
- **FR-017**: Enrolment MUST be a single file that is the sole source of truth, editable without code changes or restart-coupled deployment.
- **FR-018**: Adding or removing an enrolled subject MUST require no change other than that file and the physical handing over or return of a tag.
- **FR-019**: System MUST NOT be capable of enrolling a person who is not in physical possession of a tag. Consent is enforced by possession, not by configuration.

**Compliance — behavioural boundaries**

- **FR-020**: 🔴 Location data MUST NOT be an input to inferring operator mode, context, or availability, under any circumstance. `marlin-adr-005` (accepted) holds that mode is operator-declared and never inferred. ⚠️ **Note the framework-level tension: the `Context awareness` layer this feature implements is described in `features/_index.md` as "signal-inferred state," which reads as licence to do exactly what ADR-005 forbids.** This requirement is the boundary; the layer description should be amended to match.
- **FR-021**: System MUST distinguish machine-witnessed data from derived data, per `wearable-adr-002`'s provenance ladder. Tag identity, node, RSSI and timestamp are witnessed. Room name and person location are derived. A derived person-location MUST never be presented as witnessed.
- **FR-022**: The observation store MUST live outside the operator's vault. Precedent: `marlin-adr-010` (binaries external), `wearable-adr-002` (witness data external), and `wearable-adr-006`'s unresolved log-location concern. A per-room trace of a shared household must not ride a Syncthing channel to a degraded peer with versioning disabled.

**Consent and coverage**

- **FR-023**: A receiver placed in a resident's private room MUST be there by that resident's explicit agreement. Hosting a receiver and being located are independent choices, and the system MUST NOT require or imply either from the other.
- **FR-024**: 🔴 System MUST maintain a declared list of monitored rooms and MUST scope every absence answer to it. System MUST NOT report that a tag is absent from the house, only that it was not heard in monitored space. An unmonitored room and an absent tag are indistinguishable to this system, and that limit MUST be visible in the answer rather than buried in documentation.
- **FR-025**: Withdrawal of hosting consent MUST be supported by physically removing the node, with no code change. Removal is both a consent event and a topology change (FR-005), and MUST be recorded as both.
- **FR-026**: Any modification to Ivy MUST be preceded by notifying Fritz, its co-administrator. This is an operational requirement on deployment and maintenance, not a technical control, and it applies to initial provisioning as well as later changes.

### Key Entities

- **Node** — a fixed listening device in a known room. Attributes: identifier, room label, installed-at, last-heartbeat, liveness. One per room at launch; the design does not assume one per room.
- **Tag** — a battery-powered beacon with a fixed, operator-set identifier. Attributes: identifier, label, enrolled subject, battery level where reported.
- **Enrolment** — the binding of a tag to a subject who has physically accepted it. The access-control surface for the *being-located* axis.
- **Hosting agreement** — a resident's consent to a receiver in their room. The access-control surface for the *coverage* axis. Determines the monitored-room list that FR-024 scopes answers to.
- **Observation** — timestamp, tag, `{node → RSSI}`, live node-set. The atomic witnessed record. Includes negative observations.
- **Node health record** — per-node liveness over time, from heartbeats and last-will events.
- **Gap** — a typed interval of missing data with its cause.
- **Topology change** — a recorded event marking nodes added, removed, or relocated.

---

## Success Criteria *(mandatory)*

- **SC-001**: The operator can determine which **monitored** room holds an enrolled tag within 30 seconds of asking, without navigating a UI or configuring anything.
- **SC-002**: Location succeeds with the tag's host device completely powered off.
- **SC-003**: Over any 7-day window, **100% of gaps in the observation record are typed by cause.** Zero untyped gaps is the bar; an untyped gap is a defect, not noise.
- **SC-004**: Enrolling or unenrolling a subject requires exactly one file edit and one physical handover, with no code change, no restart, and no deployment.
- **SC-005**: A person carrying no enrolled tag produces zero records locating them, verified by walking every room.
- **SC-006**: Correct room named on ≥90% of resolution attempts for a stationary tag. ⚠️ Unvalidated — no measurement of this house's RF separability exists. This is a target to be confirmed by first deployment, and the figure may need revision downward for adjacent rooms sharing a wall.
- **SC-007**: A node losing power is reflected in the health view within one heartbeat interval.

---

## Constitutional Compliance Check

Required before planning, per the constitution's Governance section.

| Principle | Status |
|---|---|
| I. Local Sovereignty | ✅ Entirely local. No cloud, no external service, no metered dependency. |
| II. Portability Is Integrity | ✅ No LLM, no frontend framework, no vendor dependency. |
| III. Behavioral Trust Is Load-Bearing | ✅ US2 exists solely to make the system's uncertainty legible. Every FR is traceable to a testable scenario. |
| IV. The System Is the Floor, Not the Furniture | ✅ Ambient by construction. FR-009 forbids a mandatory survey step — no configuration before first use. |
| V. The Prosthetic Does Not Insist | ✅ Enrolment is opt-in and reversible; the system makes no demands of the operator. |
| VI. Init Is Consent, Not Compliance | ➖ No init flow in this feature. |
| VII. Contribute Upstream, Don't Fork | ✅ Instance-specific: room labels, node count, host addresses, tag identities. Universal: everything else — this spec is written for the umbrella repo. |
| VIII. Identity Is Opt-In, Not Default | ✅ **Strongest fit.** FR-019 makes non-enrolment the default and enforces it physically rather than by policy. |
| IX. Building for My People | ✅ Originating need is an object-permanence and working-memory deficit, not a market average. |

### Constraint resolutions — operator, 2026-09-07

**1. ✅ Message queue — APPROVED.**

The constitution forbids message queues *"unless explicitly justified and approved."* Operator approved MQTT on 2026-09-07. Justification of record: constrained ESP32 nodes speak MQTT natively and nothing else; **Last Will and Testament has no HTTP equivalent**, so FR-010 (node-down detection without polling) would degrade over REST into a polling loop that is slower and fails silently in exactly the case it exists to catch. Eight nodes at low cadence is trivial broker load.

**2. ✅ Hub host — IVY (`192.0.2.23`).**

Ubuntu, always on, Docker-clean, publickey-only SSH. Satisfies the constitution's Docker mandate without the SteamOS immutable-rootfs problem and without Gretchen's sleep problem. **Three consequences follow from the choice and belong in the design, not in someone's memory:**

- 🔴 **Ivy is shared with Fritz** (`AllowUsers fritz_admin jared_admin`), who administers services on it. **The co-administrator of the box holding the household's location trace is himself a potential data subject** — one of the bedrooms in scope. This is not necessarily wrong; mutual visibility may be preferable to a trace held on a box only one resident controls. It must be a stated property rather than an accident of host selection.
- ⚠️ **Encryption at rest follows established operator precedent** — Gretchen's restic backups to Ivy are encrypted *specifically because Ivy is shared*. The same reasoning applies to this store. **Stated honestly: a running service must read its own data, so encryption-at-rest protects the store only while the service is stopped.** Against a co-administrator with root it is largely ceremonial during operation. Filesystem permissions and a dedicated service user do most of the real work.

  ✅ **RESOLVED 2026-09-07 — Fritz has root (operator-confirmed). Encryption at rest will NOT be built for the live store.** It would protect only a stopped service and a disposed disk, while appearing to protect much more, and **false security is worse than none.** 🔑 The substantive protection is structural rather than technical: **under the two-axis consent model below, every person in this dataset chose to be in it.** A co-administrator with root over data about consenting participants is a categorically smaller problem than root over data about people who never agreed.

- 🔴 **Fritz MUST be notified before any modification to Ivy** (FR-026). He co-administers the box and runs household-facing services on it; Ivy is also Gretchen's sole DNS server, so changes there have blast radius beyond this feature.
- ⚠️ **A service updater runs on Ivy at 05:00 daily** and may restart services. This produces a **predictable daily gap**, which the design already handles via FR-012 gap markers — and which turns SC-003 into a property exercised every single day rather than a rare edge case. The container's `restart: unless-stopped` policy covers recovery. Ivy is also Gretchen's sole DNS server, so Ivy downtime has consequences beyond this feature.

**3. ✅ Storage cadence and retention — proposed default.**

🗣️ **Assistant's judgment call, offered for correction rather than approval.** Nodes publish on **change of state** — a tag's nearest node changes, or its RSSI moves beyond a threshold — **plus a fixed keepalive interval** regardless of activity, since FR-004 requires negative observations and FR-011 requires heartbeats independent of sightings.

At a 30-second keepalive across 8 nodes that is roughly 23,000 records per day before events, on the order of a few MB/day as JSONL — one file per day, per the constitution's flat-file mandate. Around 1–2 GB/year uncompressed, and it compresses well.

**Raw observations are retained indefinitely at first.** FR-002 exists so a fingerprinting layer added later can be applied to historical data; a retention policy that discards raw vectors would quietly foreclose the very deferral the data model was built to preserve. Revisit when measured volume exists, not before.

---

## Assumptions

- The operator's household is a shared, consensus-governed community house. **Node count is not fixed.** Common areas and the operator's own space are his to instrument; every other room is monitored only if its resident chose to host a receiver.
- **Discard-at-hub** (operator decision, reversing an earlier discard-at-node choice, noting the reversal is a configuration change in this direction). Nodes report every BLE device they hear; the hub filters against the enrolment list. ⚠️ Non-enrolled devices therefore transit the network. What makes this tolerable is that modern phone BLE identifiers are randomized and rotating, making them poor tracking material — **not** that the filter is trustworthy. Stated plainly because the distinction matters.
- Tags are programmable iBeacon or Eddystone beacons with fixed, operator-set identifiers. **AirTag and current Tile are excluded** — their rotating cryptographic identifiers are unmatchable by self-hosted infrastructure by design.
- Eddystone-TLM support is a **purchase criterion**, since FR-013 depends on it; without it, tag health degrades to inference from sighting continuity.
- Stock ESPresense firmware initially, isolated behind a single adapter module so a future custom firmware changes exactly one file.
- Sub-room resolution, fingerprinting and the survey subsystem are **deliberately deferred**, not rejected. The operator could not collapse that question at design time, and FR-002 makes the deferral cost near zero — a fingerprinting layer added later can be applied to historical data.
- Absence detection is **in scope as a future capability with an undecided shape**. US2 builds the substrate it would require; the detector itself is out of scope.
- Hardware: five to eight ESP32 boards plus tags, roughly $50–75 depending on how many residents opt in to hosting. Operator has cleared the spend. `project_no_paid_services_until_income` governs recurring paid services, not one-off hardware.

## Prior Art

Searched before the first design sentence, per instance doctrine (`adr-search.py`).

- **`wearable-adr-006`** (proposed, placeholder) — *"Log location observables locally at capture time; resolve them to a named place later."* FR-002 is that pattern unchanged. That ADR also leaves the log-location question unresolved; FR-022 resolves it here and the resolution should flow back.
- **`marlin-adr-005`** (accepted) — mode is operator-declared, never inferred. Source of FR-020.
- **`wearable-adr-002`** — provenance ladder. Source of FR-021.
- **`marlin-adr-010`** — external binary storage. Precedent for FR-022.
- **`marlin-adr-008`** — systemd user services. ⚠️ Superseded for framework features by the constitution's Docker requirement.
- **`exobrain-context-awareness`** — a project named in the Rupture 04 invisible-loss list. **Unrecoverable**; `git log --all` across both repos returns nothing. No prior thinking exists to reconcile.

⚠️ These would be LMF's **first feature-level ADRs**. The `<feature>-adr-NNN` convention is documented but has never been exercised, so rough edges in the convention surface here first.
