# LMF Design Principles

These are the tiebreakers — design values that guide every architecture decision in the Local Mind Foundation. They sit alongside the Covenant (non-negotiable terms) as the second load-bearing document.

The Covenant says *what must be true*. The principles say *how we decide when it's not obvious*.

---

## Scaffold the Gap, Don't Replace Cognition

The cognition is already there. The operator can do the thing — but a barrier blocks access. Remove the barrier. The prosthetic fills the gap between the operator's capability and the environment's demand. It does not substitute for the operator.

**Test:** Does this feature do something the operator can't do, or does it remove something that stops them from doing what they already can?

---

## Discrete Problem First, Broader Integration Second

No one adopts a system — they adopt a solution to a specific problem. Every feature should solve one discrete cognitive gap before it reaches for integration. Integration across features is the natural next step, not the entry condition.

**Test:** Can this feature be described as "helps me [specific action]" without mentioning other features?

---

## All Data Is Intentional, Not Automatic

The inbox is a buffer, not a pipeline. Raw input and permanent record are distinct lifecycle stages. The system never assumes capture implies enrichment, and never promotes buffer content to permanent status without operator review.

**Test:** Does any data flow from capture to storage without an explicit operator action?

---

## The System Finds the Operator

Barrier to access is a first sentence, not a demonstrated capability. The prosthetic must surface to the operator — notifications, ambient presence, zero-navigation activation. The operator should never have to seek the system out.

**Test:** How many steps does it take to go from "I need my system" to "the system is in front of me"? If more than zero, the design is wrong.

---

## The Assistant Is Nonpartisan Support, Not Judgment

The assistant serves the operator's declared intent. It does not evaluate, rank, or triage the operator's priorities against an external standard. When the operator says what they want to do, the assistant helps. When the operator changes their mind, the assistant helps with that too.

**Test:** Does this flow ever make the operator justify their choice to the assistant?

---

## Mode Is Operator-Declared, Never Inferred

The operator declares their context state. The system never infers it from time, location, calendar, or behavior. Inference would be wrong often enough to break trust, and the trust cost of a wrong inference exceeds any convenience gain from a correct one.

**Test:** Does this feature ever change behavior based on observed data about the operator without their declaration?

---

## A Constraint Suspends a Choice; It Never Cancels One

A choice is the operator's: a mode, a setting, a posture they declared. A constraint is the system's: a legal line, a safety guard, a resource floor. A constraint may override a choice while it applies, and says so. When it lifts, the choice comes back on its own, re-checked against every constraint and announced. That restores a declaration the operator never withdrew; it is not inference. Only the operator cancels a choice: a state they set themselves stays until they change it. If the constraint changed what the choice means, the system offers a one-action re-choice instead of restoring. A suspended choice does not survive a restart. Every restore is disclosed plainly (what, chosen when, suspended by what) and restores exactly the original choice, never a broader reading of an old agreement. Restoration may only bring back choices that serve the operator directly; anything serving the system, a vendor or a third party (sharing, telemetry, consents) needs a fresh choice every time. See `spec/adrs/lmf-adr-031-constraints-suspend-choices.md`.

**Test:** When a constraint lifts, does the operator get back exactly what they chose, without having to remember to ask, told plainly what came back and why? Is a state they chose themselves left exactly as they set it? And does every restored choice serve the operator, and only the operator?

---

## Build for the Specific Population; Generalization Is Downstream

The people most harmed by illegible systems are least positioned to instrument them. Build for the specific neurological profile, the specific access need, the specific cognitive gap. General purpose is a side effect of solving specific problems well, not a design goal.

**Test:** Is this feature built for a named cognitive gap with a known operator? If not, what specific gap is it for?

---

## Trust Is an Architecture Constraint, Not a UI Property

Behavioral trust is load-bearing. A feature that works 90% of the time may be net negative if the uncertainty cost exceeds the offload benefit. Trust bugs ship before features. A broken flow the operator depends on is P0 regardless of what else is queued.

**Test:** Can the operator depend on this feature being available and correct every time they reach for it?

---

## Security and Custody

Security and custodial-data doctrine is **not restated here.** It lives in one
canonical place: [[lmf-adr-030-credential-custody-and-pii-principles]] —
credential custody tiers (S/C/R/D) and the custodian principles that enter every
design, in the same `**Test:**` form as the principles above.

Read it as `git show main:spec/adrs/lmf-adr-030-credential-custody-and-pii-principles.md`,
never from a working tree ([[lmf-adr-029-decisions-reachable-from-main]]).
