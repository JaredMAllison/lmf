# Record a payment

## When
Someone says "I paid the <bill>", "<name> covered the <bill>", or "put in $X".

## Ask if missing
- Which bill (or that it is a contribution), and who paid: the shared account or a named member.
- The amount, if it differs from the bill's usual amount.
- The date, if it was not today.

## Command
Run it as described in `SETUP.md` ("Running the CLI"); `<vault>` is this vault's folder.

Bill paid:
`python -m household pay --vault <vault> "<bill title or file name>" [--from <shared|member>] [--amount <amount>] [--date <date>]`

Without `--from` the bill's own default payer is used. A payment from a member is recorded as given.

The command refuses, with a reason, when:
- the bill is already paid for this cycle: the payment is a cycle ahead of the due date, or it comes too soon after the last payment (within 3 days for a weekly bill, 7 days for any other), or the bill is `done`. Check with the operator that it really is a second payment, then add `--again`;
- the bill is `cancelled`.

`--again` records an extra charge, not a new cycle: the payment is written to the ledger and `last_paid` is updated, but the due date does not move.

A shared-account payment dated before the last reconciliation is refused by the ledger check; report it to the operator and do not change the journal.

Money put in by a member:
`python -m household contribute --vault <vault> --member <member> --amount <amount> [--date <date>]`

## Report back
What was recorded and who paid, and for a bill, its new due date (unchanged after `--again`). If the command refused, say why in plain words. Never describe anyone as owing or behind.
