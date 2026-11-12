# Open the ledger

## When
Someone says "start the books", "the shared account has $X to begin with", or "set the opening balance".

## Ask if missing
- The shared account's balance on the starting day.
- The starting day (a date, YYYY-MM-DD).

## Command
`python -m household open --vault <vault> --date <date> --balance <amount>`

This runs once. If the journal already has transactions it refuses; do not work around that.

## Report back
The opening balance that was recorded. If it refused, say the ledger is already open.
