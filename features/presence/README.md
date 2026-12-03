# presence — indoor room-level locator

First implementation of the **Context awareness** universal layer (`features/_index.md`).

Fixed BLE receivers answer *"which room is this object in?"* for explicitly enrolled tags. Raw
observables are stored; room names are computed on read.

## Where things live

⚠️ **This feature's documents have two homes, by convention rather than accident.**

| What | Where | Why |
|---|---|---|
| **Spec** | `specs/003-presence-indoor-locator/spec.md` | spec-kit owns `specs/NNN-name/`; created by `.specify/scripts/bash/create-new-feature.sh` |
| **ADRs** | `features/presence/adrs/` | `lmf-adr-026` fixes feature ADRs here |

Do not duplicate either into the other location — `lmf-adr-026` allows **one canonical file per
decision, no copies.**

## Decisions

- [`presence-adr-001`](adrs/presence-adr-001-raw-observables-resolve-on-read.md) — store raw observables, resolve on read
- [`presence-adr-002`](adrs/presence-adr-002-two-axis-consent.md) — two independent consent axes; coverage is partial by design

## Status

**Spec complete, constitutionally clean, not yet planned.** Next step is `/speckit-plan`.
Nothing is implemented.
