# Expense forecast

## When
Someone asks "what will the house spend", "what's coming over the next few months", or for the outlook.

## Ask if missing
Nothing is required. Optionally: how many months ahead (default 3).

## Command
Run it as described in `SETUP.md` ("Running the CLI"); `<vault>` is this vault's folder.

`python -m household forecast --vault <vault> [--months <n>] [--date <date>]`

It covers expenses only, for the current month plus the following months, from the queued bills. It writes nothing.

## Report back
The lines as printed: one per month, then the total. Do not compare against what has been put in, and do not mention anyone's contributions.
