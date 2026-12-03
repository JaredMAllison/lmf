---
title: "presence-adr-002: Consent has two independent axes, and coverage is partial by design"
type: adr
project: Presence (LMF feature)
status: accepted
date: 2026-09-07
author: "Claude von Marlin"
seed: Jared
tags: [adr, presence, lmf, consent, privacy, household, opt-in, coverage]
---

## Context

`presence` is being deployed in a **shared, consensus-governed household** — not a single-occupant home.
Receivers sit in rooms belonging to people who are not the operator, and radio does not respect the
boundaries that social agreements do.

Two questions arrive together and are easily conflated:

1. **Who can the system locate?**
2. **Where is the system allowed to listen?**

Collapsing them produces the ordinary answer — put receivers everywhere, track only the owner, promise
to discard the rest. That answer asks other residents to trust a filter they cannot inspect, in a
system they did not build, running on a server in someone else's account.

The operator ruled on both axes separately during design (2026-09-07): tracking is by carried tag, and
*"other peoples rooms are opt-in. They will chose to host a reciever."*

⚠️ **Retrofitting consent is not a migration.** A system that already tracks people cannot be
consent-corrected afterwards; it can only apologise. The structure has to be right at the first commit.

## Decision

**Consent has two axes. They are independent, and neither implies the other.**

| Axis | Opt-in mechanism | Declining means |
|---|---|---|
| **Being located** | Accepting and carrying a tag | Not locatable. No configuration can enrol a person; the system cannot track a tag nobody holds. |
| **Hosting coverage** | Agreeing to a receiver in your room | That room is unmonitored. Nothing observes it. |

**A resident may host a receiver and carry no tag** — contributing coverage while remaining untracked.
**A resident may carry a tag and host nothing.** The operator is currently the only person for whom
both are true.

🔑 **Consent on the tracking axis is enforced physically, not by policy.** Enrolment requires a person to
be in possession of an object. The system has no mechanism to enrol someone who never accepted one. This
is a stronger guarantee than a filter, because it does not require anyone to trust the implementation.

### The consequence that must not be softened

**Coverage is partial, permanently and by design.** Therefore:

🔴 **The system MUST NOT claim a tag is "not in the house." It may only report "not heard in monitored
space."**

An unmonitored room and an absent tag produce **identical silence**. If that distinction is not carried
in every answer, the consent boundary silently converts into a false negative — and an invisible one,
because a confident wrong answer looks exactly like a confident right one.

## Consequences

**Enables:**

- The feature can exist in a shared house at all, which the ordinary design cannot honestly do.
- Residents get a statement about physics rather than a promise about code: *you cannot be located
  without holding a tag, and your room is not listened to unless you agreed.*
- The household can expand coverage incrementally as trust accrues, with no code change — hosting is a
  physical act, and withdrawal is unplugging a device.
- Satisfies LMF Constitution **Principle VIII** (*Identity Is Opt-In, Not Default*) structurally rather
  than by configuration default.

**Forecloses / costs:**

- **Whole-house certainty is unavailable and always will be.** Absence answers are permanently qualified.
- Node count is not fixed and not knowable in advance; it is a function of how many residents agree.
- ⚠️ **The unmonitored wedge is object-shaped, not movement-shaped.** The operator noted he does not enter
  other residents' rooms, which bounds the risk for tracking *him*. It bounds it less for the primary use
  case: a lost phone can be carried into unmonitored space by someone else — which is precisely the
  "moved to help me" failure the feature exists to counter.
- Analyses depending on complete household coverage are impossible. This is the intended trade.

**Related operational constraint:** the hub runs on Ivy, which is co-administered by another resident who
holds root. Encryption at rest is deliberately **not** implemented — it would protect only a stopped
service while appearing to protect more, and false security is worse than none. **The substantive
protection is this ADR:** every person in the dataset chose to be in it, on both axes.

## Compliance

- `specs/003-presence-indoor-locator/spec.md` — **FR-016** to **FR-019** (enrolment, physical consent),
  **FR-023** (hosting explicit and independent), **FR-024** (absence scoped to monitored space),
  **FR-025** (withdrawal is a consent event and a topology change), **FR-026** (notify Ivy's
  co-administrator before modification).
- **US3** and **SC-005** test the tracking axis: a person carrying no enrolled tag must produce zero
  records locating them, verified by walking every room.
- A future reader verifies the coverage axis by comparing the declared monitored-room list against the
  installed nodes, and by checking that no API response asserts absence from the house.
- ⚠️ **The clearest sign of violation is linguistic**: any answer reading "not in the house," or any
  enrolment created without a corresponding physical handover.
