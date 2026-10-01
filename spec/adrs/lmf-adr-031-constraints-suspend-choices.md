---
title: "LMF-ADR-031: A constraint suspends a choice; it never cancels one"
type: adr
project: Local Mind Foundation
status: accepted
date: 2026-09-30
parent_adr: []
tags: [adr, lmf, doctrine, principles, operator-declared, trust, guard, state]
---

## Context

LMF systems hold two kinds of state that look alike and are not:

- **A choice**: something the operator declared. A mode, a setting, a capture posture. It is theirs.
- **A constraint**: a condition the system enforces regardless of the choice. A legal line, a safety guard, a resource floor. It is the system's.

When a constraint forces state away from a choice, the system must decide what happens when the constraint lifts. Until now, LMF doctrine answered by omission. **"Mode Is Operator-Declared, Never Inferred"** (`spec/principles.md`) was read to mean nothing may ever raise a mode except the operator, so a constraint's override became permanent until the operator noticed and re-chose.

That reading failed in practice on 2026-09-30. The wearable's capture guard (Marlin `wearable-adr-008`) forced Passive Off when the operator left home, which was correct, because an open mic in public is unlawful without notice. He came home, and Passive stayed Off **2 h 39 min** unnoticed. The guard had cancelled a choice the operator never withdrew, and the burden of remembering to restore it fell on the faculty the prosthetic exists to support.

The operator, 2026-09-30, verbatim:

> *"Right. Uh, so turning it off when I leave is is for is is a safety measure, not something I'm not choosing to turn it off. It's just a, a safety measure of the uh, safety feature, which means that automatically turning it back on, if it was automatically turned off, makes sense. And if I manually turn it off, then it makes sense that I would have to manually turn it back on."*

> *"Yes, drop the reminders, keep push-to-talk. This concept of re-enabling states needs to be part of doctrine. And the separation between a choice and a constraint and how I prefer to engineer that dynamic."*

## Decision

**A constraint may suspend a choice while it applies. It never cancels it. Only the operator cancels a choice.**

1. **Keep the two apart in the model.** The system records the operator's choice separately from the state a constraint imposed, and records which constraint imposed it. Effective state = the choice, as permitted by the constraints in force.
2. **A constraint suspends, and says so.** When a constraint overrides a choice, the system announces it and names the constraint (`principles.md`: trust is an architecture constraint; Marlin `wearable-adr-003`: failover is legible).
3. **When the constraint lifts, the choice comes back on its own, and says so.** Restoring is **not inference**: it reinstates something the operator declared and never withdrew, and it is not a guess about what they want now. The system re-checks every constraint before restoring, and announces the restore.
4. **An operator's own change is a new choice.** A manual Off is not suspended; it is chosen. It persists until the operator changes it, and no constraint lifting brings back the old state.
5. **If the constraint changed what the choice means, it is not the same choice.** Example: the mic that was declared is no longer attached. Then the system does not restore. It offers the operator a **one-action** way to choose again.
6. **Suspension is bounded by the episode.** A suspended choice survives only while the system runs. After a restart the system starts from its safe default, because the restart broke the continuity that made the old choice still current. A feature may set a shorter bound; it may not set a longer one without its own ADR.

### Test (for `spec/principles.md`)

**When a constraint lifts, does the operator get back exactly what they chose, without having to remember to ask? And is a state they chose themselves left exactly as they set it?**

## Consequences

- **Refines, does not replace,** "Mode Is Operator-Declared, Never Inferred." The declaration is still the only source of a mode. What changes is that a declaration persists through a constraint instead of being erased by it.
- **Removes a hidden burden** that fell on working memory, which is the faculty the operator's prosthetics compensate for: noticing that a safety override has ended and re-choosing.
- **Costs:** every guarded feature needs the choice and the constraint as separate state, a cause attached to every override, and restore logic that re-checks all constraints. That is more state than a single "current mode."
- **Risk:** a restore the operator didn't expect. Mitigated by the announcement (2, 3), the same-meaning rule (5), and the episode bound (6).
- **First application:** Marlin `wearable-adr-012`: the guard-forced Off on leaving home resumes Passive when home returns. A detach-forced Off does not resume (rule 5), and an operator Off is never resumed (rule 4).
