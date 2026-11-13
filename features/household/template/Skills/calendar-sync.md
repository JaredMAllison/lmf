# Sync the calendar

## When
Someone says "sync the calendar", "pull in the phone changes", or "the calendar looks out of date".

## Command
Run it as described in `SETUP.md` ("Running the CLI"); `<vault>` is this vault's folder.

`python -m household calendar sync --vault <vault>`

It pulls the calendar, merges it with the event notes, then pushes the result back. Add `--no-network` to merge only (offline).

## If it reports a conflict
An event changed on both the note and the calendar. Nothing was overwritten. Tell the seat holder, and settle it with `python -m household calendar resolve "<event>" --keep note` (or `--keep calendar`).

## If it refuses
A refusal is protective. Read the reason, do not work around it, and see `SOPs/calendar.md` ("When a sync refuses").
- **Calendar files missing from `Events/.ics`:** local copies were lost. Restore them (e.g. `git checkout -- Events/.ics`) and run the sync again. `--force` never overrides this.
- **Many events vanished from the calendar at once:** more often an outage or the wrong account than a real clean-up. Tell the seat holder, who confirms in the calendar app. Only if the deletions are real, run again with `--force`. Never use `--force` without that confirmation.
- **vdirsyncer says a storage "was completely emptied":** stop and tell the seat holder. Never use vdirsyncer's own `--force-delete`.

## If the push fails
The notes are already updated locally. The next sync retries. Phone edits made meanwhile come back as conflicts, not overwrites.

## Report back
What was created, updated, cancelled or conflicted; or that it was already in sync. If it fails, give the error and say that nothing was changed.
