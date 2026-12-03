# Add an event

## When
Someone says "put <thing> on the calendar", "add an event", or "we have a house meeting on <date>".

## Ask if missing
- What it is, the date, and the time (or that it lasts all day).
- An end time, a location, or a repeat, if any.

## Command
Run it as described in `SETUP.md` ("Running the CLI"); `<vault>` is this vault's folder.

`python -m household event add --vault <vault> --title "<title>" --start "<YYYY-MM-DD or YYYY-MM-DD HH:MM>" [--end <same form>] [--location "<place>"] [--rrule "<rule>"]`

A start with no time is an all-day event.

## Report back
The event's title and when it is.
