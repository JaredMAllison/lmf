# Record a payment

## When
Someone says "I paid the <bill>", "<name> covered the <bill>", or "put in $X".

## Ask if missing
- Which bill (or that it is a contribution), and who paid.
- The amount, if it differs from the bill's usual amount.

## Command
`python -m household pay --vault <vault> <bill>` (add `--by <member>`; `--again` only if the operator confirms a second payment in the same cycle).
For money put in: `python -m household contribute --vault <vault> <member> <amount>`.

## Report back
What was recorded, the bill's new due date, and the shared balance. If the command refused, say why in plain words. Never describe anyone as owing or behind.
