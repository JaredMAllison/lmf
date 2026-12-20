# Feature Specification: Vault Schema — a declared type registry for LMF vaults

**Feature Branch**: `005-vault-schema`
**Created**: 2026-09-26
**Status**: Draft

**Input (2026-09-26)**: Operator, on the Marlin vault: "I feel that the current version is quite ad-hoc. Useful, but not centrally organized, or at least not visualizable." → "Lets a crystal clean clean audit along with B. What do we have, what can we generalize to recognizeable entities, etc." → "brainstorm a system foe this. consider lmf doctrine and my won user needs." Trigger: per-project idea notes, a new note type about to be added with no entity model to add it to.

**Evidence**: Marlin `Thinking/vault-entity-audit-2026-09-26.md`. Witnessed census of 1099 notes: 42 `type:` values (corrected from 43 on 2026-09-26), 6 documented in `System/Vault/schemas.md`, 156 notes without a type, 9 ranked defects. Only one typed relationship carries real volume (task → project, 234 links).

**Operator decisions (brainstorm, 2026-09-26)**:
1. **First consumer is the Assistant** (routing, validation, surfacing, knowing what a new note needs); the human map and cheap new types follow.
2. **Enforcement (d):** the Assistant's own writes must conform; existing notes are flagged in context with a proposed fix, never changed unprompted.
3. **Unfitting content (d):** stays in the inbox; `/marlin-enrich` proposes a new type there, added only on operator approval.
4. **Approach 1:** one YAML registry file at the vault root, with `schemas.md` generated from it.

**Governing decisions**: `lmf-adr-023` (per-vault schema declaration, consumers adapt, accepted) · `lmf-adr-013` (indexes generated from frontmatter, accepted) · `lmf-adr-026` (one canonical file, no copies, accepted) · `lmf-adr-028` (vault kind: instance / extension, accepted) · `marlin-adr-059` (generate from a manifest, never maintain the output, accepted) · `marlin-adr-061` (task status values; deferral is a date, accepted) · `marlin-adr-047` (authorship tracks the writer, accepted) · `marlin-adr-056` (inbox entry contract; no interpretation at capture, accepted) · `spec/vault.md` (VAULT.md, stub). Covenant terms 2 (portability), 3 (behavioural trust), 4 (the system is the floor), 5 (the prosthetic does not insist).

**Scope**: the registry format; loader, resolver, validator, census, renderers and CLI; Marlin's seeded registry; generated `schemas.md` and map; capture/enrich integration; the `idea` type. **Out of scope**: normalizing existing drift (renames across many files; separate, per-item, backed up, operator-approved); idea surfacing in `/project-reload` beyond what the `idea` type needs; an LMF base schema shared across instances (possible later; see *Open questions*); cockpit visualization.

## User Scenarios & Testing *(mandatory)*

### User Story 1 — The Assistant writes notes that match the registry (Priority: P1)

When `/marlin-capture` or `/marlin-enrich` creates or edits a note outside the inbox, the drafted note is validated against its type before it is written. Findings are fixed before the write. The operator never has to correct a field the Assistant got wrong.

**Why this priority**: the Assistant is the main source of new drift, and holding its own writes to the registry costs the operator nothing. Decision 2.

**Independent test**: draft a task with a status outside the enum and a `project:` pointing at a non-project note; `validate` returns two findings; after the fix, zero.

**Acceptance scenarios**:
1. **Given** a drafted task with `status: deferred`, **when** validated, **then** a finding names the legacy value and its replacement (`queued` + `available_from`, ADR-061).
2. **Given** a draft whose type is not registered, **when** validated, **then** the finding is `unregistered-type` and the content is routed to the inbox, not written.
3. **Given** the registry is broken or the CLI is missing, **when** capture runs, **then** the Assistant says so plainly and captures to the inbox only (which needs no type). Capture never fails because of this feature.

### User Story 2 — Enrich flags drift in context and proposes the fix (Priority: P2)

While enrich is already working in a note, it reports that note's findings and proposes a correction. Nothing changes without approval. Notes enrich does not touch are not scanned during the session.

**Independent test**: enrich touches a legacy-format note; the finding and a proposed diff appear; declining leaves the file byte-identical.

### User Story 3 — A new type is born deliberately (Priority: P2)

An inbox item fits no registered type. Enrich proposes a new type (name, family, fields, enums, link targets) as a diff to `vault-schema.yaml`. On approval the registry is updated, then the note is written as that type.

**Independent test**: the proposal is a valid registry diff (the loader accepts the patched file); declining leaves the registry unchanged and the item in the inbox.

### User Story 4 — The drift report reproduces the audit (Priority: P3)

`vault-schema drift` walks the vault and reports findings grouped by type and finding kind. On Marlin, the first run agrees with the 2026-09-26 audit.

### User Story 5 — The human view and the map are generated (Priority: P3)

`vault-schema render docs` regenerates `schemas.md`; `render map` emits a Mermaid diagram of families, types and typed link fields with live counts. Neither output is edited by hand.

### User Story 6 — Project ideas are the first new type (Priority: P3)

`idea` is added through the registry, not by convention: family `thought`, folder `Projects/ideas/`, `project:` link to `project` (one or more), `status: new | considered | adopted | rejected`, `revisit_after:` date (deferral is a date, per ADR-061), `adopted_as:` link for what it became, and a dated log in the body.

### Edge cases

- Frontmatter that does not parse: a `parse-error` finding naming the file; never a crash.
- A file in a foreign format (skill, memory): resolved by a `match:` rule; validated only against what that rule declares.
- A link that resolves to two notes with the same stem: an `ambiguous-link` finding.
- A note matching no type and no rule: `unregistered-type`, reported, never "fixed".
- An extension vault (Athenaeum, RPG vaults) with its own `vault-schema.yaml`: the feature works identically; nothing Marlin-specific is hardcoded.

## Requirements *(mandatory)*

### The registry format

- **FR-001**: The registry is one YAML file, `vault-schema.yaml`, at the vault root, referenced from `VAULT.md` when that file exists. It is the single canonical declaration; every other schema document is generated from it.
- **FR-002**: The registry declares `schema_version`, `families`, `field_groups`, `types`, and optionally `exclude` (directory names or globs the census skips, e.g. `Private`).
- **FR-003**: A **family** is a named grouping with a description. Families are registry-only; notes never carry a `family:` field.
- **FR-004**: A **field group** is a named set of field declarations reused by types (e.g. `provenance`, `lifecycle_dates`). A field has one meaning wherever its group is used.
- **FR-005**: A **field declaration** has a datatype, one of `text | date | enum | link | bool | number | map`, optionally `list: true`; `required` (default false); for `enum`, `values`; for `link`, `to:` (one or more type names); and optional `meaning`.
- **FR-006**: A **type** declares `family`, optional `folder`, `groups`, `fields`, optional `legacy`, and optional `match`.
- **FR-007**: `legacy` records known drift: renamed fields (`{old: new}`), retired enum values (with their replacement), and retired type names. Legacy usage is a `legacy` finding (informational), never an `invalid` one.
- **FR-008**: `match` resolves files that follow a foreign format by path glob (`fnmatch`, where `*` also crosses `/`), assigning the declaring type to every matched file.
- **FR-009**: The registry is self-validated on load: every `to:` names a declared type, every group referenced exists, no enum is empty, no type is declared twice. A self-check failure is fatal and names the fault.

### Behaviour

- **FR-010**: Type resolution order: a `match` rule for the path, else the `type:` field, else a `legacy` retired type name, else `unregistered`.
- **FR-011**: Finding kinds: `parse-error`, `unregistered-type`, `missing-required`, `bad-enum`, `bad-datatype`, `link-wrong-type`, `link-dangling`, `ambiguous-link`, `legacy`, `unknown-field`. Two classes: **informational** (`legacy`, `unknown-field`; notes may carry extra fields) and **invalid** (all others). "Findings above informational" in FR-013 and "`invalid`-class" in the success criteria mean the second class.
- **FR-012**: The validator is a pure function of (registry, path, frontmatter, link index) with no I/O.
- **FR-013**: The CLI provides `validate <file|->`, `drift`, `render docs`, `render map`. Output is JSON by default for skills, with `--text` for people. Exit codes: 0 no findings above informational, 1 findings, 2 registry or usage error.
- **FR-014**: `drift` and `render` read the vault only. `render docs` writes exactly one file (`System/Vault/schemas.md` in Marlin, configurable), and only when invoked.
- **FR-015**: The CLI never modifies a note.

### Integration

- **FR-016**: `/marlin-capture` and `/marlin-enrich` validate every drafted note before writing it outside the inbox, and fix findings before the write.
- **FR-016a** *(added 2026-09-26)*: **Known bypass: Knowledge Loom's MCP write tools** (`create_note`, `edit_note`, `replace_lines`, `insert_after_heading`, `append_to_file`) let any MCP client write notes without going through a skill, so FR-016 does not cover them. Until Loom validates its own writes (see *Open questions*), the vault's vendor adapter instructions (`CLAUDE.md`, and later `VAULT.md`) direct the Assistant to create and retype notes through the skills, and to use Loom's raw write tools only for edits that do not touch frontmatter.
- **FR-017**: `/marlin-enrich` shows findings for each note it touches, with a proposed fix, applied only on approval.
- **FR-018**: `/marlin-enrich` proposes a new type as a registry diff for inbox items that fit no type; applied only on approval, and the diff must pass FR-009.
- **FR-019**: If the CLI or registry is unavailable, skills state it plainly and fall back to inbox-only capture.
- **FR-020**: Skill instructions reference the CLI and the YAML file, not a vendor-specific hook mechanism, so any model can follow them (Covenant term 2).

### Marlin seeding

- **FR-021**: Marlin's first `vault-schema.yaml` registers every type in use on 2026-09-26, with current drift recorded under `legacy`, so that the first `drift` run flags nothing the audit classed as drift as `invalid`.
- **FR-022**: Normalization of existing notes is excluded from this feature.

## Key entities

- **Registry**: the YAML file; families, field groups, types.
- **Type**: a kind of note; fields, family, folder, legacy, match.
- **Finding**: `{path, type, kind, field, detail, suggested_fix}`.
- **Link index**: map from lowercased note stem and path to note(s), built once per run.

## Success criteria *(mandatory)*

- **SC-001**: Against a read-only copy of Marlin, `drift` parses 1099 notes and resolves 42 distinct raw `type:` values, matching the audit, before and after seeding.
- **SC-002**: After seeding, zero `invalid`-class findings for drift the audit recorded; every audit defect appears as a `legacy`, `link-*`, `parse-error` or `unregistered-type` finding.
- **SC-003**: The two known parse errors are reported by path on the first run.
- **SC-004**: Over the first two weeks of use, no note written by capture or enrich outside the inbox has an `invalid`-class finding.
- **SC-005**: A declined fix or declined type proposal leaves the file or registry byte-identical.
- **SC-006**: Adding the `idea` type is a registry diff only; no code change.
- **SC-007**: `render docs` output, rendered again with no registry change, is byte-identical (deterministic).

## Architecture

LMF feature at `features/vault_schema/` (underscore for Python imports), CLI `scripts/vault-schema`, Python 3 with PyYAML. Units, each with one responsibility:

| Unit | Responsibility | I/O |
|---|---|---|
| `frontmatter.py` | parse frontmatter and wikilinks | none |
| `registry.py` | load and self-validate the YAML | reads one file |
| `resolve.py` | path + frontmatter → type | none |
| `linkindex.py` | wikilink target → file, Obsidian-style | none |
| `validate.py` | one note → findings | none |
| `census.py` | walk the vault, parse frontmatter, build the link index, run validation | reads the vault |
| `render.py` | registry + census → markdown docs, Mermaid map | none (returns text) |
| `seed.py` | notes → draft registry | none |
| `cli.py` | argument parsing, output formatting, the one file write for `render docs` | stdout, one file |

The census parser is the 2026-09-26 audit script, promoted and tested.

## Rollout

1. **Core**: registry, resolver, validator, census, CLI; Marlin's seeded registry. Gate: SC-001, SC-002, SC-003.
2. **Generated view**: `render docs` replaces the hand-written `schemas.md`, on a vault branch, diff reviewed by the operator before merge.
3. **Skills**: capture and enrich integration (FR-016 to FR-019).
4. **Ideas**: the `idea` type via the registry (SC-006).

## Testing

- **Fixture vault** inside the feature folder, one note per case: typed note, `match` rule, unknown type, legacy field, retired enum value, wrong-target link, dangling link, ambiguous link, broken YAML. Resolver and validator are tested against each.
- **Registry self-check**: a bad `to:`, a missing group, an empty enum, a duplicate type each fail with a named fault.
- **CLI integration** on the fixture vault: exact, deterministic JSON; exit codes per FR-013.
- **Acceptance** against a read-only copy of Marlin: SC-001 to SC-003.
- **Development isolation**: no test or development run touches the live vault; only the explicit, operator-reviewed `render docs` in rollout step 2 writes to it.

## Open questions

- **Knowledge Loom as a registry consumer** *(added 2026-09-26)*. Loom is LMF's canonical grounding service, maintained upstream by [odinkirk](https://github.com/odinkirk) and never forked (`lmf-adr-024`, `lmf-adr-004`), so none of this is built in LMF's copy. It would be an upstream feature request: when `vault-schema.yaml` is present, Loom (1) labels graph nodes by type and family and edges by link field, (2) filters search by type or family, and (3) validates frontmatter on its write tools, closing the FR-016a bypass at the source. The registry stays the declaration and Loom is one consumer of it (`lmf-adr-023` pattern), so the contract never depends on one engine. Loom and this feature also both parse every note; that is not a reason to merge them, but it is a reason not to add a third parser.

- **LMF base schema.** Several types (task, project, daily, adr) likely recur in every instance. An LMF-shipped base registry that vaults extend would serve "contribute upstream"; deferred until a second vault adopts the registry and the overlap is observed rather than guessed.
- **`author` split.** Defect 1 needs a decision on field names for speaker (quotes) and creator (reading). Recorded here as `legacy` at seeding; the rename is normalization work.
- **ADR `project:`.** On ADRs it is a namespace display name, not a link. Either declare it as `enum` of namespaces, or rename it (`namespace:`). Seed as `text` with a `legacy` note.
- **An ADR.** No decision covers a vault entity model; one should be written once this spec is accepted (`lmf-adr-031`).
- **Deployment for skills.** Skills need a stable path to the CLI that does not depend on which branch `~/git/lmf` is checked out on. Decided in plan B.
