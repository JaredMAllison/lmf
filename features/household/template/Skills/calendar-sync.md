# Sync the calendar

## When
Someone says "sync the calendar", "pull in the phone changes", or "the calendar looks out of date".

## Command
Run it as described in `SETUP.md` ("Running the CLI"); `<vault>` is this vault's folder.

`python -m household calendar sync --vault <vault>`

It pulls the calendar, merges it with the event notes, then pushes the result back. Add `--no-network` to merge only (offline).

## If it reports a conflict
An event changed on both the note and the calendar. Nothing was overwritten. Tell the seat holder, and settle it with `python -m household calendar resolve "<event>" --keep note` (or `--keep calendar`).

## If it refuses to cancel many events
Many events vanished from the calendar at once, which is more often an outage or the wrong account than a real cleanup. Say so and ask the seat holder. Only if the deletions are real, re-run with `--force`.

## Report back
What was created, updated, cancelled or conflicted; or that it was already in sync. If it fails, give the error and say that nothing was changed.
