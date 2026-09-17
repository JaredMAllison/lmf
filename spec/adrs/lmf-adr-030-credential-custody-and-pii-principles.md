---
title: "LMF-ADR-030: Credential Custody Tiers and PII Custodian Principles"
type: adr
project: Local Mind Foundation
status: accepted
date: 2026-09-17
parent_adr:
  - lmf-adr-006-instance-trust-profiles
tags: [adr, lmf, security, credentials, pii, custody, privacy, enforcement]
---

## Context

[[lmf-adr-006-instance-trust-profiles]] defines four — now five — instance trust
profiles, each specifying which enforcement components are required, optional, or
excluded: `tools.config.yaml` path scoping, Ed25519 signing, AuditLogger,
TransferGate, the fail-closed chain.

That matrix runs on **one axis**: how much a third party can verify about what the
assistant did. It protects the third party **from the assistant**.

**Nothing in LMF states what the deployer owes the people whose data the deployer
holds.** The two profiles that most need it have the least: Close Family
([[lmf-adr-019-close-family-trust-profile]]) and Household both carry near-zero
enforcement, on the correct reasoning that trust is established outside the system
between consenting adults. That reasoning is sound for *what the AI may touch*. It
is silent on *how the deployer stores what the deployment produces*. There is no row
in the matrix for "the deployer is holding another operator's password hash," and no
principle that says whether holding the password itself would be worse.

This is not a deferred enterprise concern. It arrives with adoption. LMF's stated
growth path is deployment to people the deployer already knows — a seeded init from
the deployer's own knowledge, spreading by word of mouth through family
(lmf-adr-019). **That path makes every successful deployer a custodian by default.**
The moment a second person uses an instance you administer, you hold their
credentials, their verifiers, or their data, and usually all three.

Three instance-level decisions have already made custodial choices without naming
the principle behind them:

- `marlin-adr-040` — SMS gateway keys are **per-person and portable**
- `marlin-adr-017` — trusted contact model for the same gateway
- `marlin-adr-044` — ttyd phone shell: "defence-in-depth, no single layer trusted"

Each re-derived its reasoning locally. `marlin-adr-040` in particular chose exactly
what Part 1 below prescribes, and had no doctrine to cite for it.

**Observed failure, 2026-09-17.** An audit of the reference deployment (Marlin on
Gretchen, with a shared server) found: an encrypted backup repository and the key
that decrypts it living on the same host; five network listeners bound to `0.0.0.0`
with authentication unrecorded; one of those with no authentication at all; and a
router-wide tunnel that makes "LAN-only" not a boundary. None of these are exotic
attacks. They are **unstated defaults** — each one a decision nobody made.

**The retrieval half of the problem is worse than the doctrine half.** A generic
security standard already existed in the deployer's global assistant instructions
for the entire period — OWASP Top 10, injection, input validation at boundaries,
exposed secrets — and prevented none of the above. A general checklist is not
reached for at the moment of writing code. A named doctrine with checkable tests
can be. The retrieval mechanism is a separate decision; this ADR is the thing it
retrieves.

## Decision

Two parts. Part 1 classifies secrets so that storage rules follow from
classification instead of being re-argued per service. Part 2 states the custodian
principles that enter **every** design process, in the same `**Test:**` form as
`spec/principles.md`.

---

### Part 1 — Every secret is classified by whose it is

| Tier | What it is | Storage rule |
|---|---|---|
| **S — Self** | A credential belonging to the operator alone. Loss is the operator's own problem and the operator can recover it. | Canonical password store. Never in a vault note, a git repository, a plaintext file, or a downloads directory. |
| **C — Custodial verifier** | A construct that can **check** another person's credential but cannot **reveal** it. A bcrypt or argon2 hash; a public key. | Standard storage, standard backup. Compromise leaks a verifier, not a secret. This is the tier to design into. |
| **R — Custodial recoverable** | Another person's secret that the operator can read. Their actual password, a bearer token issued to them, a recoverable session key. | **Do not be in this tier.** See below. |
| **D — Third-party data at rest** | Not a credential. Another person's content or PII under the operator's custody: writing, medical records, school records, message history. | Encrypted at rest, and governed by Part 2 — encryption alone does not discharge the obligation. |

**Tier R is a design failure, not a storage problem.**

If a design requires the operator to hold a readable credential belonging to another
person, **the design is wrong and gets re-architected** — to a verifier (Tier C), to
delegated authentication, or to a secret the person holds themselves. Improving how
a Tier R secret is stored is not a remedy; it is an acceptance.

There is exactly one acceptable Tier R case: a secret the person **deliberately
issued to the service** knowing the operator can read it, with that understanding
recorded. An API key a housemate pastes into a shared tool is Tier R by consent. A
password the operator captured, reset, or was told over dinner is not.

This is what `marlin-adr-040` already chose when it made gateway keys per-person and
portable. Portable means the person holds them. That decision now has a doctrine to
cite.

---

### Part 2 — Custodian principles

These enter every design process, alongside the design tiebreakers in
`spec/principles.md`.

#### Custody Is Declared, Not Discovered

A design states whose data it will hold, and in which tier, **before** it is
implemented. Custody found during review is a defect even when the storage turns out
to be adequate, because nothing verified it.

**Test:** Can you name every person whose data this feature stores, and the tier of
each item, without reading the implementation?

#### No Third-Party PII in Third-Party Systems

Data belonging to the people you serve does not enter a service you do not control.
No spreadsheet service, no hosted document, no SaaS tracker, no paste site, no
issue tracker.

**This includes putting it in a prompt to a hosted model.** A prompt is a
transmission to a third party, and it is the easiest of these to do by accident —
pasting a user table into a chat window to "just get help formatting it" is the
modern form of the plaintext spreadsheet.

**Test:** If that service published a breach notice tomorrow, would one of the
people you serve be named in it?

#### Hold the Verifier, Not the Secret

Given a choice between a construct that can check a credential and one that can
reveal it, take the one that checks. This is the design move that makes Tier R
avoidable rather than merely discouraged.

**Test:** If this store were dumped in plaintext, could the operator authenticate as
somebody else?

#### Custody Requires Consent and an Exit

A person whose data you hold can be told what you hold, and can have it removed. A
custodial relationship with no exit is not custody; it is retention.

**Test:** Can you answer "what do you have of mine?" and "delete it" without reading
code?

#### Encryption at Rest Is Not Consent

Encrypting another person's records on a host that a third party administers is a
**mitigation**, not an authorization. The subject agreed to the operator holding
their data. They did not necessarily agree to the operator's choice of host, its
other administrators, or its backup destinations.

**Test:** Does anyone with host access learn something the subject did not agree to
share *with that person*?

#### The Key and the Ciphertext Do Not Share a Host

Encrypted data and the means to decrypt it are separate assets and live on separate
machines. A backup whose key sits beside it is a backup with one point of
compromise, and a key stored inside the thing it protects is circular and useless
for recovery.

**Test:** Does the compromise — or the loss — of any single machine yield both the
encrypted data and the means to decrypt it?

#### Blast Radius Before Convenience

A listener bound to all interfaces is a decision, not a default. So is an
unauthenticated port, and so is a tunnel that makes a local network non-local.
Record the reachable set at the time of binding, because the alternative is
rediscovering it during an audit.

**Test:** Can you name every network from which this listener is reachable,
**including tunnels and forwarded ports**?

#### The Assistant Is Inside the Threat Model

An agent with shell access is a principal, not a tool. A secret it can read is a
secret that can reach a transcript, a log, a crash report, or a model provider. This
constrains *where* secrets live relative to agent working directories, and it is a
reason to prefer environment- or agent-scoped access over a readable file in a
project tree.

**Test:** Will this secret be readable inside an agent session, and does it need to
be?

---

### Part 3 — Declaration

A feature spec that touches credentials or personal data carries a `custody` block,
which is the concrete form of *Custody Is Declared, Not Discovered*:

```yaml
custody:
  subjects: [operator, <named others or roles>]
  tiers:
    - { item: "cockpit login", tier: C, store: ".htpasswd (bcrypt)" }
    - { item: "vault contents", tier: D, store: "encrypted repo, off-host" }
  consent: <how recorded, for any tier R or D>
  exit: <how a subject's data is removed>
```

An empty `custody` block is a valid and meaningful answer — it asserts the feature
holds nothing. A **missing** one is an undeclared design.

## Consequences

**Enables:**

- Storage decisions follow from classification rather than being re-argued per
  service, which is what `marlin-adr-040`, `marlin-adr-017`, and `marlin-adr-044`
  each did independently.
- A second axis on lmf-adr-006 that the trust profiles never covered, without
  reopening the profile matrix — the two are orthogonal and compose.
- A doctrine specific and checkable enough to be worth retrieving at design time,
  which a generic OWASP checklist demonstrably was not.
- Custody becomes a stated property of an LMF deployment, which matters the moment
  LMF reaches anyone the deployer does not live with.

**Forecloses:**

- Holding recoverable credentials for other people as an ordinary practice. Tier R
  now requires either re-architecture or recorded consent.
- Treating encryption at rest as the end of the obligation.
- Binding a service to all interfaces without recording why.

**Trade-offs:**

- **Tier C is not always reachable.** Some integrations only offer a bearer token
  that the operator must hold. The principle does not pretend otherwise; it forces
  the consent record instead of letting the token be filed silently.
- **The `custody` block is process weight** on small features. Accepted, because an
  empty block costs four lines and the failure mode it prevents is the one that
  actually occurred.
- **This ADR states the floor; it does not raise it automatically.** Nothing here
  enforces itself. That is the subject of the retrieval decision, and until that
  exists this document has the same weakness as the security section it replaces.

## Compliance

**This ADR is the canonical security doctrine for LMF.** There is deliberately **no
`spec/security.md`** — a separate doctrine file beside this one would be a second
copy and would drift, which `lmf-adr-026` forbids. `spec/principles.md` carries a
pointer to this file, not a restatement.

Verification for a future reader:

1. **The doctrine is reachable from `main`** (`lmf-adr-029`), addressed as
   `git show main:spec/adrs/lmf-adr-030-credential-custody-and-pii-principles.md`.
   Never read from a working tree.
2. **It is retrievable by the existing gate.** `scripts/adr-search.py` covers
   `spec/` entirely, so the terms in this file are already reachable by the
   search mandated before any design decision.
3. **A feature spec touching credentials or PII carries a `custody` block.** Its
   absence is the reviewable defect.
4. **Each principle has a Test.** A review that cites this ADR should be able to
   answer the tests, not merely name the principles.

⚠️ **Retrieval at code-writing time is NOT yet enforced by this ADR.** Unlike "about
to make an architectural decision," which lmf-adr-029's task record correctly
observed is not a detectable event, **"about to write code" is detectable** — it is
a tool call. That makes a harness-enforced gate possible here where it was not
possible for ADR retrieval generally. That mechanism is a separate decision and is
not in force yet.
