# Resolve a calendar conflict

## When
The bulletin shows "Calendar conflict on <event>", a sync report says an event "changed on both sides", or someone asks which version of an event is right.

## Ask if missing
- Which event (title, file name or uid).
- Which version the operator wants to keep. Ask this only after showing both. Never choose for them, and never infer the answer from which looks newer or more complete.

## Command
Run it as described in `SETUP.md` ("Running the CLI"); `<vault>` is this vault's folder.

1. Show both versions. The note is in `Events/<event>.md`; the calendar copy is in `Events/.ics/` (the `SUMMARY`, `DTSTART`, `DTEND`, `LOCATION`, `DESCRIPTION` and `RRULE` lines). Read them out side by side: title, when, where, repeat.
2. When the operator has said which to keep:
   `python -m household calendar resolve "<event>" --keep note --vault <vault>`
   or `--keep calendar` to take the calendar's version.
3. Then propagate it:
   `python -m household calendar sync --vault <vault>`

## Report back
Both versions as shown, which one the operator kept, and that the sync went through. If the sync was refused, say why and follow `SOPs/calendar.md`; never pass `--force` without the seat holder confirming in the calendar app.
