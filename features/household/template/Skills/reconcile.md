# Reconcile with the bank

## When
Someone reads out the bank balance, or says "check the books against the bank".

## Ask if missing
- The balance the bank shows.
- The date it was read, if not today.

## Command
`python -m household reconcile --vault <vault> --balance <amount> [--date <date>]`

The command exits normally whether the figures match or not. A match is recorded as a balance assertion and resolves any open mismatches. A mismatch is appended to `Ledger/mismatches.md`; the journal is never corrected to make it agree.

## Report back
Whether the ledger agrees. On a mismatch, give both figures (bank and ledger) and say it was flagged in `Ledger/mismatches.md`. Do not adjust anything to make it agree, and do not guess at the cause.
