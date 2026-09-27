# vault-schema

A declared type registry for LMF vaults. One YAML file at the vault root,
`vault-schema.yaml`, declares the vault's note types: their families, fields,
datatypes, allowed values, which link fields point at which types, and known
legacy drift. Tools read the declaration instead of hardcoding conventions
(`lmf-adr-023`, generalised).

Not to be confused with `features/schema/`, which holds JSON Schemas for LMF
package manifests.

## Commands

Run from anywhere with the launcher:

    scripts/vault-schema validate NOTE [--as REL_PATH] [--vault PATH]
    scripts/vault-schema validate - --as REL_PATH        # a draft on stdin
    scripts/vault-schema drift [--text]                   # whole-vault findings
    scripts/vault-schema render docs [--out FILE]         # generated schemas doc
    scripts/vault-schema render map                       # Mermaid diagram
    scripts/vault-schema seed [--exclude GLOB ...]        # draft a registry

Output is JSON unless `--text` is given. Exit codes: 0 no invalid findings,
1 invalid findings, 2 registry or usage error. The CLI never modifies a note;
`render docs --out` is the only command that writes a file.

## Finding kinds

Invalid: `parse-error`, `unregistered-type`, `missing-required`, `bad-enum`,
`bad-datatype`, `link-wrong-type`, `link-dangling`, `ambiguous-link`.
Informational: `legacy`, `unknown-field`.

## Modules

| Module | Responsibility |
|---|---|
| `frontmatter.py` | parse frontmatter and wikilinks (pure) |
| `registry.py` | load and self-validate the registry |
| `resolve.py` | note → type (pure) |
| `linkindex.py` | wikilink target → file, Obsidian-style (pure) |
| `validate.py` | one note → findings (pure) |
| `census.py` | walk the vault; the only module that reads notes |
| `render.py` | registry + census → docs, Mermaid (pure) |
| `seed.py` | notes → draft registry (pure) |
| `cli.py` | argument parsing, output, the one file write |

Spec: `specs/005-vault-schema/spec.md`. Tests:
`python3 -m pytest features/vault_schema/tests -q`.
