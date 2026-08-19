---
title: "LMF ADR-022: Multi-User Shared Vault Architecture"
type: adr
project: LMF
status: accepted
date: 2026-05-16
amended_by: "[[lmf-adr-028-sharing-orthogonal-to-vault-kind]]"
tags: [adr, lmf, vault, architecture, multi-user]
---

> ⚠️ **Amended 2026-08-19 by [[lmf-adr-028-sharing-orthogonal-to-vault-kind]].**
>
> **Still current:** the three-tier role model (Admin / Contributor / Reader). ADR-028 retains it in full and builds on it.
>
> **No longer current, do not cite:**
> - *"MUSV is a first-class LMF vault type."* Sharing is orthogonal to vault kind. Kinds are `instance` / `project vault` / `knowledge vault`; multi-user is a property of the access table, not a type.
> - *"Marlin remains single-user."* Falsified by [[marlin-adr-050-multi-operator-exobrain]] (2026-07-14), which made Robin a full second operator on Marlin. The correct rule is that **instance Admin is non-transferable**, not that instances cannot be shared.
> - *"Wren's Reader access ... deferred until her LMF instance is built."* A Reader needs read-only **dispatch into an extension**, not an instance. The deferral was an artifact of the wrong model.
>
> **Retyped:** Athenaeum is a `knowledge vault` (an extension), not "the first MUSV."

## Context

LMF has operated exclusively on single-user personal exobrain vaults — Marlin (Jared), Prosper0 (work context), Scribner (Robin's writing). Each vault has one owner and one LMF instance.

The Athenaeum (Wren's education vault) is the first case where a knowledge vault is meaningfully shared by multiple people with different relationships to its content. Jared owns and administers it. Robin is an active co-author. Wren is the subject — she should be able to see her world, but not modify the canonical record.

This pattern will recur. A Community Vault is the next anticipated instance. The role model needs to be canonicalized now, as doctrine, before more vaults follow.

## Decision

Introduce **Multi-User Shared Vault (MUSV)** as a first-class LMF vault type.

A MUSV has explicit roles. Three tiers are defined:

| Role | Access | Notes |
|---|---|---|
| **Admin** | Read + Write + Structural control | Owns the vault. Sets roles. Final authority on schema and organization. |
| **Contributor** | Read + Write + Own tasks | Full participant. Can create, modify, and resolve their own tasks. Cannot restructure the vault. |
| **Reader** | Read only | Can see all vault content. Cannot write. |

**Reference implementation: Athenaeum**

| Person | Role | LMF Instance |
|---|---|---|
| Jared | Admin | Marlin |
| Robin | Contributor | Scribner |
| Wren | Reader | Deferred — no instance yet |

Wren's Reader access is implemented through direct Obsidian access until her LMF instance is built. This is intentional deferral, not a gap.

Robin's Contributor access is initially through direct Obsidian. Tooling to route Scribner's writes into Athenaeum is a low-priority sub-project of Athenaeum.

## Consequences

**Enables:**
- LMF can now model family, community, and educational shared knowledge spaces
- Role model is reusable for Community Vault, employer vaults, and future MUSVs
- Robin's Scribner instance gains a second vault context (education) alongside her writing vault — Scribner is not single-vault by definition

**Forecloses:**
- MUSVs are not a feature of personal exobrain vaults — Marlin remains single-user. The distinction matters: a MUSV is a shared resource, not an extended personal vault.

**Trade-offs:**
- Write access without tooling means Robin writes directly in Obsidian, which bypasses any LMF capture discipline. This is acceptable short-term; tooling resolves it.
- No conflict resolution protocol yet. When Jared and Robin disagree on a curriculum entry, Admin wins by default. This is a social decision, not a technical one.

**Open questions (not resolved by this ADR):**
- How does a Contributor's LMF instance authenticate to a vault that isn't its home vault?
- Does each MUSV need its own CLAUDE.md / instance context layer?

## Compliance

- Each MUSV must have a `README.md` or `CLAUDE.md` at its root declaring roles explicitly.
- Task ownership in a MUSV is tracked by a `owner` field in task frontmatter (Jared or Robin, not just the vault).
- LMF instance configs that reference a MUSV must declare their access level (`admin` | `contributor` | `reader`).
- See [[Athenaeum]] for the reference implementation.
