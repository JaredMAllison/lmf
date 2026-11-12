# Reconcile with the bank

## When
Someone reads out the bank balance, or says "check the books against the bank".

## Ask if missing
- The balance the bank shows, and the date it was read.

## Command
`python -m household reconcile --vault <vault> <balance> [--date <date>]`

## Report back
Whether the ledger agrees. On a mismatch, give both figures and the difference, and say it was flagged in `Ledger/mismatches.md`. Do not adjust anything to make it agree.
