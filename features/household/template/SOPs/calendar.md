---
title: Calendar
domain: calendar
updated: 2026-11-26
---
# Calendar

## For everyone
1. To add or change something on the shared calendar, do it on your phone. It shows up in the house notes within about 15 minutes.
2. If the bulletin shows a "Calendar conflict" warning for an event, tell the seat holder. Two versions of the event exist and someone has to choose.
3. To get the shared calendar on your phone, follow `HOUSEMATES-CALENDAR.md`.

## Purpose
Keep the event notes in `Events/` and the shared calendar telling the same story. The notes are the truth; the calendar is a display layer that housemates can also edit from their phones. Nothing here is ever deleted.

## Trigger
Someone adds, moves or cancels an event (in a note or on a phone); the timer runs; the bulletin shows a calendar warning; a sync was refused.

## Steps
1. Events are added by note (`event add`) or on a phone. Both are fine: phone edits flow into the notes on the next sync, with no approval step.
2. `calendar sync` pulls the calendar, merges it with the notes, then pushes the result back. The timer runs it every 15 minutes, so a change shows up on the other side within about 15 minutes. Run it by hand with the `calendar-sync` skill when someone is waiting.
3. If the bulletin or a sync report says an event is in conflict, use the `resolve-conflict` skill. The seat holder settles it with `calendar resolve <event> --keep note|calendar`, then runs `calendar sync`.
4. A sync that stops is protecting something. Find the reason in the table below before doing anything else.

## When a sync refuses
| It says | What it means | Respond by |
|---|---|---|
| Calendar files the vault expects are missing from `Events/.ics` (the integrity check) | Local copies were lost (deleted folder, bad checkout). Syncing would push the loss out or cancel real events. `--force` does not override this, on purpose. | Restore `Events/.ics` from a commit made after the last successful sync (`git checkout <commit> -- Events/.ics`), then run `calendar sync` again. From an older commit, expect conflicts: the seat holder resolves each one. If the missing file belongs to an event already in conflict, the message names it: `calendar resolve <event> --keep note` settles it instead. No commit to restore from: stop the timer and ask the maintainer. Never delete `Events/.sync-state.json`. |
| More than half the known events (and more than 3) vanished from the calendar at once (the mass-vanish guard) | Far more often an outage, the wrong account or an emptied calendar than a real clean-up. | Open the calendar app and confirm. Only if the deletions are real, run `calendar sync --force`. If they are not, leave it and find out why. |
| vdirsyncer says a storage "was completely emptied" | vdirsyncer's own safety stop, for the same reason. | Do the same checks: restore `Events/.ics` (from a commit made after the last sync, as above) if the local folder is the empty one, confirm in the calendar app if the calendar is. Never use vdirsyncer's own `--force-delete`; it would spread the emptiness to the other side. |
| vdirsyncer failed (network, expired sign-in, bad config) | Nothing was changed. | Fix the cause (see Troubleshooting) and run `calendar sync` again. |

A refused or failed timer run is not silent. It is written to `Logs/household.log`, and the bulletin shows `⚠️ Last calendar sync was refused at <time>: <reason>` (or `failed at <time> (<step>, vdirsyncer exit <code>): <error>`) until a later networked sync succeeds; a `--no-network` run does not clear it. If no networked sync has succeeded for 2 hours the bulletin shows `⚠️ Calendar last synced <time> (timer may be stopped)`. Never add `--force` to the timer. Only one sync or resolve runs at a time; a second one stops with "another calendar sync is running" and changes nothing.

## What to expect
- **A failed push.** The notes are already updated locally; the next sync retries the push. Anything edited on a phone in the meantime comes back as a conflict, not an overwrite.
- **Edits during the push.** The push is a full two-way sync, so a phone edit can arrive while it runs. Such an event is reported as "changed on the calendar during the push" and settled on the next sync: as a conflict if the note changed too, as a normal update or cancellation otherwise.
- **Old copies.** A calendar copy older than the last synced one (a git restore, an old backup) comes back as a conflict instead of being taken over the note, but only where the calendar stamps it: a lower `SEQUENCE`, or the same `SEQUENCE` with an earlier `LAST-MODIFIED`. A copy that differs in neither is not caught. So the rule stands: restore only from a commit made after the last sync.
- **Conflicts.** Changed on both sides since the last sync: both versions are kept, the note gets `sync_conflict: true`, the bulletin flags it. Neither side changes until `calendar resolve`. Whoever resolves it looks at both versions first; an assistant never picks one itself.
- **Deletions.** Deleting an event on a phone sets the note to `status: cancelled` and the calendar then shows it cancelled. Deleting an already-cancelled event on a phone is final: it stays gone from the calendar. A note deleted by hand is recreated from the calendar copy, with a warning.
- **Limits.**
  - Changing the time of a repeating event from the note side does not move one-off changes made on phones (single moved or edited occurrences). Change those on a phone or in the calendar app.
  - The bulletin follows the note, so a date a phone skipped (an EXDATE) can still be listed.
  - An all-day event's `end` is exclusive: a one-day event on Nov 20 ends Nov 21, or has no end.

## Troubleshooting
`Logs/household.log` has one JSON line per command: what ran, with which flags, and what happened, refusals and vdirsyncer errors included (with the step that failed and the tail of its error text). Read it first. `grep '"command": "calendar sync"' Logs/household.log | tail` shows the recent syncs. A run stopped with Ctrl-C is not logged. The log is never edited by hand.

## Files touched
- `Events/*.md` (event notes)
- `Events/.ics/` (the local copy vdirsyncer mirrors; do not edit by hand)
- `Events/.sync-state.json` (what the last good sync saw; do not edit or delete by hand; not committed to git)
- `Events/.pulled-deletions.json` (calendar deletions waiting to be applied; not committed)
- `Events/.sync.lock` (held while a sync or resolve runs; not committed)
- `Logs/household.log`
- `vdirsyncer.conf` (outside or inside the vault, never containing secrets)

## Command
All commands are `python -m household <command> --vault <path>`, run as described in `SETUP.md` ("Running the CLI"):

| Command | Skill | Does |
|---|---|---|
| `event add` | `Skills/add-event.md` | create an event note |
| `calendar sync` | `Skills/calendar-sync.md` | pull, merge, push |
| `calendar resolve` | `Skills/resolve-conflict.md` | settle an event changed on both sides |

Housemates add the shared calendar to their phones using `HOUSEMATES-CALENDAR.md`.
