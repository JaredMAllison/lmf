---
title: "LMF-ADR-014: Persona Over Model — Model Name Never Surfaces"
type: adr
project: lmf
status: accepted
date: 2026-04-30
tags: [adr, lmf, ariel, persona, identity]
---

## Context

The orchestrator assembles ARIEL.md + memory + skills into a system prompt each turn. The underlying model (Qwen2.5 7B, or any future swap) is an implementation detail. The question was whether the model identity should ever be visible to the operator — either in responses or in the UI.

The UI already displays "Ariel von Marlin" with the model listed as a runtime detail (not as the assistant's identity). The question was whether to formalize this as an LMF-level principle.

## Decision

The model name never surfaces as part of the assistant's identity. The persona — Ariel, assembled by the orchestrator from identity doc + memory + skills — is what the operator interacts with. The model is an implementation detail visible only in runtime/infrastructure views (stack spec, admin console), never in conversation.

This is an LMF-level decision applying to all deployments: Ariel von Marlin, Ariel von Prosper0, and any future instances.

## Consequences

**Enables:**
- Model swaps (Qwen → Llama → future model) without any operator-facing identity disruption
- Clean separation between persona (stable, operator-facing) and model (variable, infrastructure)
- Consistent with the LMF naming convention — the vault name, not the model, defines identity

**Forecloses:**
- Operators relying on model-specific behavior as a stable interface — behavior may shift on model swap

**Requires:**
- System prompt explicitly instructs the model to identify as Ariel, never as the underlying model name

## Addendum 2026-09-21: persona in weights (exploratory, not adopted)

*This addendum records a hypothesis. It does not change the Decision above, and nothing in it is adopted. Adopting any part of it would require updating or superseding this ADR first ([[lmf-adr-026-adr-governance-and-namespacing]] §3).*

**The question.** The Decision assumes the persona lives entirely in the prompt: the orchestrator assembles it each turn and the model is interchangeable. Can the operator profile, assistant identity and LMF doctrine instead be carried by the model's weights, deeper than an orchestrated prompt? Yes. Open-weight models only; closed hosted models expose no weights.

**Layers, shallowest to deepest:**

| Layer | What it does |
|---|---|
| Prompt (current) | Persona reassembled per turn; edits are instant |
| Context distillation | Train on outputs generated *with* the persona prompt, with the prompt removed from the training input; the model behaves as if it were present |
| Supervised fine-tune (LoRA / QLoRA) | Train on example conversations demonstrating the behavior, not on the source documents |
| Preference tuning (DPO) | Chosen/rejected pairs; suited to "never do X" rules (no directives, no close prompts before 23:00) |
| Activation steering | Edit internal activations directly; research-grade |

**Bake vs. retrieve boundary.**
- **Dispositions bake well:** tone, values, the Covenant, how to work with the operator's neurology. Constitution-style training is precedent.
- **Facts must stay retrieved:** vault state, dates, medical details. Baked facts go stale silently, are stated with confidence, and cannot cite a source, which breaks provenance.
- **The prompt remains the override layer.** Weights set the default disposition; the orchestrator still assembles current state and corrections on top.

**Why bake: adherence first, context second.**
- **Adherence (primary).** Small models follow long system prompts unreliably: instructions at the start and end hold, the middle drifts, and a rule that is only *stated* each turn can be dropped under load. A trained disposition does not depend on the model attending to it. For a ~7B model this is likely the larger benefit.
- **Context budget (secondary, real).** The binding constraint is the context window, not raw VRAM. Marlin's orchestrator runs with `num_ctx` 8192; `JARED_PROFILE.md` alone is ~1,200 tokens and `System/Memory/` totals ~55K tokens, so persona text already competes with vault reads and replies for a fixed budget. Every persona token baked out is returned to working material.
- **VRAM (minor).** Context is held in the KV cache, roughly 55 KB per token for a Qwen2.5-7B-class model, so a few thousand persona tokens is a few hundred MB. An adapter costs tens of MB, or nothing once merged into the base.
- **What it does not buy.** Reasoning is done by the weights, not by free VRAM; freed context buys room for more material to reason *over* and longer thinking output. The prompt does not reach zero: current state, recent corrections and facts are still assembled per turn.

*Figures witnessed 2026-09-21 on Gretchen (`~/git/ariel/init.py`, `System/Memory/`); the per-token KV figure is an estimate from the model architecture, not measured.*

**Per-operator adapters.** A LoRA adapter is a small, swappable file on a shared base model. That maps onto multi-operator instances: one base model, one adapter per operator, selected the way `MARLIN_OPERATOR` selects the operator lens today.

**Tension with this ADR.**
- *"Model swaps without identity disruption"* weakens. An adapter is trained against one specific base model, so swapping the base means retraining the persona.
- *Persona vs. model* gains a third term. The adapter is persona-bearing but lives in infrastructure. The split would become **base model** (infrastructure, swappable), **adapter** (persona, versioned per operator), **prompt** (current state and overrides).
- *Inspectability.* A prompt is human-readable and diffable; weights are not. A doctrine change becomes a retrain, and the adapter would need its training data and source-doctrine commit recorded to stay traceable.

**Relation to the fitting process.** The correction ledger ([[lmf-adr-027-correction-ledger]]) already produces the training data. A flagged correction is a preference pair as recorded: what the assistant said is *rejected*, the operator's correction is *chosen*. Baking would be a fourth stage after flag → tag → promote: **compile** the promoted set into the adapter. Fitting sessions ([[behavioral-neurology-fitting]]) become the curation step with no added work.

- **The adapter is a build artifact, never a source.** adr-027 makes revocability first-class ("only as permanent as I find it useful"). Weights cannot un-learn one rule, so the adapter is always rebuilt in full from the vault's promoted feedback. Demoting a rule stays cheap: drop it and rebuild. The vault remains the source of truth.
- **Operation, not init.** At init there is almost nothing to train on; the profile is still forming ([[lmf-adr-018-louisoix-init-phase]]). Baking pays off once fitting has accumulated corrections. In operation it is a periodic recompile, on a cadence or when promotions accumulate, never continuous online learning, which would drift without an audit trail.
- **An optional extension, never a requirement.** Training needs a GPU. An instance at the hardware floor must be fully functional on prompts alone, so baking cannot be a requirement of the core fitting process. Operator-confirmed 2026-09-21.

**Preconditions before this could be proposed:** a working local runtime, GPU capacity for QLoRA on a ~7B base, and a training-data pipeline that can be regenerated from the vault on each doctrine change.
