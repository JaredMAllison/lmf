# House finances

## Purpose
Keep one true record of what the household's shared money did: what came in, which bills were paid, and whether the bank agrees with the ledger.

## Trigger
A member says they paid a bill or put money in; a bank balance is read; a new bill appears; someone asks what is coming up.

## Steps
1. Open a new bill: write a note in `Bills/` from `_bill-template.md` (or run `open`).
2. Record money a member put in with `contribute`.
3. Record a bill payment with `pay`; the bill's due date advances. A second payment in the same cycle is refused unless `--again` is given.
4. Compare the bank's balance with the ledger using `reconcile`. A mismatch is flagged in `Ledger/mismatches.md`, never corrected silently.
5. Run `bulletin` for the house summary and `forecast` for the next three months of expected spending.

## Files touched
- `Ledger/house.journal` (only through the CLI, checked before every write)
- `Ledger/mismatches.md`
- `Bills/*.md`

## Command
All commands are `python -m household <command> --vault <path>`:
- `open`, `contribute`, `pay`, `reconcile`, `bulletin`, `forecast`

Reconciliation transactions use the description `Reconciled with bank`. Bill transactions use the bill's `title` as the description and carry the comment `bill:<file stem>`.
