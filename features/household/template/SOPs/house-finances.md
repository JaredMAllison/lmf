---
title: House finances
domain: finances
updated: 2026-11-26
---
# House finances

## For everyone
1. To tell the house you paid a bill or put money in, say so to the seat holder (in person, in the chat, or as a Moot item). Include what it was for, how much, and the date.
2. To see what is coming up and what has been paid, read the house bulletin.
3. If a number looks wrong, tell the seat holder. You never need to fix the records yourself.

## Purpose
Keep one true record of what the household's shared money did: what came in, which bills were paid, and whether the bank agrees with the ledger.

## Trigger
A member says they paid a bill or put money in; a bank balance is read; a new bill appears; someone asks what is coming up.

## Steps
1. Once, at the start: record the opening balance with `open`.
2. Add a bill: write a note in `Bills/` from `_bill-template.md`. Titles must not contain `;`, `=`, `|` or control characters, must not start with a date, `*`, `!` or `(`, and must not be `Reconciled with bank`.
3. Record money a member put in with `contribute`.
4. Record a bill payment with `pay`; the bill's due date advances. A payment a cycle ahead of the due date, one within 3 days (weekly bills) or 7 days (all others) of the last payment, or one for a `done` bill, is refused unless `--again` is given. `--again` records an extra charge: it updates `last_paid` but does not advance the due date. A `cancelled` bill is an error. A shared-account payment dated before the last reconciliation is refused by the ledger check; report it to the operator and do not change the journal.
5. Compare the bank's balance with the ledger using `reconcile`. A mismatch is appended to `Ledger/mismatches.md`, never corrected in the journal; a later match resolves the open mismatches dated on or before it.
6. Run `bulletin` for the house summary (add `--posted` when it is actually sent) and `forecast` for the expected spending ahead.
7. Adding a member or a category: edit `household.yaml` AND add the matching `account` line to `Ledger/house.journal` (`account equity:members:<member>` or `account expenses:house:<category>`). The journal is checked strictly, so a missing line makes writes fail.

## Files touched
- `Ledger/house.journal` (written only through the CLI, checked before every write; edited by hand only to add `account` lines)
- `Ledger/mismatches.md`
- `Ledger/bulletins.log`
- `Bills/*.md`
- `household.yaml`

## Command
All commands are `python -m household <command> --vault <path>`, run as described in `SETUP.md` ("Running the CLI"):

| Command | Skill | Does |
|---|---|---|
| `init` | `Skills/new-household.md` | create a vault from the template |
| `open` | `Skills/open-ledger.md` | record the opening balance, once |
| `contribute` | `Skills/record-payment.md` | record money a member put in |
| `pay` | `Skills/record-payment.md` | record a bill payment, advance the bill |
| `reconcile` | `Skills/reconcile.md` | compare the bank balance with the ledger |
| `bulletin` | `Skills/bulletin.md` | print the house bulletin; `--posted` records it |
| `forecast` | `Skills/forecast.md` | expense-only outlook; writes nothing |

Reconciliation transactions use the description `Reconciled with bank`. Bill transactions use the bill's `title` as the description and carry the comment `bill:<file stem>`.

Events and the calendar are covered in `SOPs/calendar.md`.
