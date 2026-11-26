---
title: Updating SOPs
domain: sops
updated: 2026-11-26
---
# Updating SOPs

## For everyone
1. If an SOP is wrong, missing or out of date, tell the seat holder: in person, in the chat, or as a Moot item.
2. You never need to edit an SOP yourself.
3. To point someone at an SOP in a note, write `SOPs/<name>.md`, or `SOPs/<name>.md#steps-3` for one step. Never paste a full web address into a note.

## Purpose
Keep the household's procedures correct, findable and linkable. The files in `SOPs/` are the truth; the SOP reader shows them as they are and never edits them.

## Trigger
An SOP is wrong or stale; a new recurring household job appears; Moot asks for one to be added or removed.

## Steps
1. Citing an SOP: write `SOPs/<name>.md`, or `SOPs/<name>.md#steps-3` for one step. Never paste a full web address into a note. The reader turns these into live links, and they keep working when the host changes.
2. Fixing an existing SOP: the seat holder edits the file directly, sets `updated` in the frontmatter, and commits with a message saying what changed and why.
3. Adding or removing an SOP goes to Moot first, because Moot governs the seat's SOP list.
4. Removing an SOP means setting `status: retired` in its frontmatter. Retired SOPs stay in the folder (nothing is deleted); the reader hides them unless asked and shows a "Retired" banner on the page.
5. Never rename an SOP file. Its address is its file name, so a rename breaks every link to it.
6. Step links use the section and the step number (`#steps-4`), so they shift when steps are inserted. Prefer adding steps at the end, or link to the section (`#steps`) instead.
7. A new SOP starts from `SOPs/_sop-template.md`: frontmatter with `title`, `domain` and `updated`, then the six sections in order. `domain` is free text; an SOP without one is listed under "Other".

## Files touched
- `SOPs/*.md`

## Command
None. SOPs are edited by hand. To read them in a browser, see `Skills/sop-reader.md`.
