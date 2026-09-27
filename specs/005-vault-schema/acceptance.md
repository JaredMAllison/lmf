# Acceptance — Marlin registry against the audit snapshot

**Snapshot:** Marlin vault commit `b3e30f6` (the 2026-09-26 audit's commit), `git archive` to `/tmp/vault-schema-snapshot`. The live vault was not read.
**Registry:** `specs/005-vault-schema/marlin-vault-schema.yaml`
**Command:** `scripts/vault-schema drift --vault /tmp/vault-schema-snapshot --registry specs/005-vault-schema/marlin-vault-schema.yaml` (exit 1: invalid findings present, as expected)

## Results

| Criterion | Expected | Observed |
|---|---|---|
| SC-001 notes parsed | 1099 | 1099 |
| SC-001 distinct raw types | 42 | 42 |
| SC-002 bad-enum / missing-required | 0 / 0 | 0 / 0 |
| SC-002 bad-datatype | 0 absorbed drift | 4, all genuine note defects, reported (see below) |
| SC-003 parse errors | the 2 known files | `Insights/agentic-design-pattern-decision-tree-validation.md`, `Outbox/cockpit-build-plans/2026-06-03-gv-gateway-reconcile.md` |

## Finding summary

`{"bad-datatype": 4, "legacy": 61, "link-dangling": 9, "link-wrong-type": 1, "parse-error": 2, "unknown-field": 112, "unregistered-type": 28}`

Invalid findings: 44 (bad-datatype 4, link-dangling 9, link-wrong-type 1, parse-error 2, unregistered-type 28). Informational: 173 (legacy 61, unknown-field 112).

## Reported, not absorbed

Four `bad-datatype` findings are defects in individual notes, not seeding drift. Widening the fields to `text` would hide them and switch off validation for every other note of the type, so they are reported like dangling links:

| Note | Field | Value | Defect |
|---|---|---|---|
| `Decisions/_template.md` | `date` | `'YYYY-MM-DD'` | template placeholder |
| `Images/hank-occu-call-talking-points.md` | `date` | `'unknown'` | placeholder |
| `Projects/cognitive-prosthetic-cockpit-roadmap.md` | `project` | `cognitive-prosthetic-cockpit` | plain text, not a `[[link]]` |
| `Quotes/design-principles-under-uncertainty.md` | `source` | `[[the-unspoken-codex vault design session]]` unquoted | YAML reads it as a nested list |

The one `link-wrong-type` is `Thinking/game-design-concept-assumed-priors.md` → `related: [[Inbox.md]]`; the inbox is deliberately untyped.

## Registry changes made during acceptance

- `adr.date`, `image.date`: set to `date` (the drafter chose `text` because of the two placeholders above).
- `image.file_path`: `list: true` (one merged `image-stub` note carries a list).
- `quote.source`: `list: true`.
- `project-changelog.updated`, `project-changelog.reviewed`, `project-roadmap.reviewed`: not required (the merged `changelog` / `roadmap` notes lack them).
- Validator fix, not a registry change: `text` accepts YAML auto-typed dates (57 daily `title:` values and outbox `printed:` values), commit "fix(vault-schema): text fields accept YAML auto-typed dates".

## Widened

None.
