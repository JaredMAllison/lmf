# House bulletin

## When
Someone asks "what's going on with the house money", "what's coming up", "write the bulletin", or posts the bulletin to the house.

## Ask if missing
Nothing is required. Optionally: how many days ahead to look (default 14), and whether this bulletin is being posted.

## Command
Run it as described in `SETUP.md` ("Running the CLI"); `<vault>` is this vault's folder.

To read it:
`python -m household bulletin --vault <vault> [--days <n>] [--date <date>]`

To read it and record that it was posted (writes the date to `Ledger/bulletins.log`):
`python -m household bulletin --vault <vault> --posted`

Without `--posted` nothing is written. A posting date earlier than the last one posted is refused.

## Report back
The output as printed. It lists bills due within the window by date (past-due ones included, with no "late" wording), and what has been covered since the last bulletin with who paid. Do not add per-person comparisons, shortfalls or "who hasn't" lines.
