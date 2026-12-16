# Implementation Plan: Reader "Copy to"

**Spec**: `specs/006-reader-copy-to/spec.md` · **Code repo**: cockpit (`~/git/cockpit`), branch `feat/reader-copy-to`
**Created**: 2026-12-15

## Approach

One small server module, one route, one Reader control. No new dependencies. The cockpit stays "edit and reload, no compilation" (React via CDN, Babel standalone).

### Server: `holotable/reader_copy.py` (new, pure functions + thin I/O)

- `strip_frontmatter(text) -> str`: same rule as `markdownBlocks` in `intel.js` (first line `---`, up to the next `---` line).
- `outbox_note(source_path, body, destination, operator, now) -> (filename, text)`: pure. Slug from the source filename stem; `-YYYY-MM-DD`; collision suffix chosen by the caller against the directory.
- `inbox_text(entry, path, selection) -> str`: pure. No selection: `"<entry> ([[path]])"` (or `"[[path]]"` if entry is empty). With selection: `"<entry>\n\nFrom [[path]]:\n\n> ..."` (each selection line prefixed `> `). Fed to the existing `append_capture`.
- `append_to_open(map_text, line) -> str`: pure. Inserts `line` after the last non-blank line of the `## Open` section (before the next `## ` heading or end of file). Raises if there is no `## Open`. Every other byte preserved.
- `copy(vault, request, operator, now) -> dict`: dispatches; resolves and guards paths (inside the vault, no dot segment, `.md`, exists); re-reads the map's status via `holotable/session_maps.py` before writing; writes atomically (temp file + replace) for map and Outbox.

### Route: `POST /api/reader/copy` in `cockpit.py`

Inside the existing `do_POST` (JSON only, same-origin check already there). Size cap like `VIEW_MAX_BYTES`. Returns `{ok, written}` or `{ok: false, error}` with 400/404/409/500.

### Client: COPY TO in `ReaderView` (`holotable-ui/Holotable.jsx`)

- A `COPY TO` chip next to MAP / BROWSE, on note pages only.
- Menu: Clipboard · Outbox · Map · Inbox.
- Clipboard: selection inside the Reader's scroll element if any, else `strip frontmatter` of the loaded text; `navigator.clipboard.writeText`; "copied" or the failure.
- Outbox / Inbox / Map: a small inline panel with one text field (destination for Outbox, "your words" for map/Inbox), a map picker when more than one map is open (from the existing `/api/sessionmaps`), SEND and CANCEL. Selection captured when the menu opens (clicking away clears a browser selection).
- Result line under the chip: "sent to Outbox/…", "on the inbox", "on map 2026-12-15-01", or the error.
- Pure helpers (frontmatter strip, selection-in-element test) in `holotable-ui/intel.js` or a new `holotable-ui/copy.js`, tested in `tests-js/`.

### Docs

- Amend `docs/superpowers/specs/2026-12-11-session-map-reader-design.md`: the cockpit may append one line to Open of an open map (decision 8, 2026-12-15).
- README: the COPY TO control. CHANGELOG entry.

## Testing

- Python (`tests/test_reader_copy.py`): each pure function; byte-preservation of maps (only the one line differs); Outbox never overwrites; path guards; closed-map refusal; no `## Open` refusal; Inbox one-line and payload forms through the real `append_capture`.
- Route (`tests/test_reader_copy_route.py`): following `test_append_inbox_route.py`, JSON-only and cross-origin refusal, each destination end to end on a tmp vault.
- JS (`tests-js/copy.test.js`): frontmatter strip parity with the Python rule.
- Manual, on the deck: each destination from the holotable through the tunnel; check the files.

## Deploy

Cockpit image builds from a committed ref (`lmf-adr-055`): merge to main, then `floor_setup apply` rebuilds `cockpit-jared`. **That apply needs the LMF backup branch (`feat/backup-rclone-transport`) merged first**, or main's floor_setup rejects the deck's `floor.toml`.

## Constitution check

Local sovereignty (all writes local, no service); the prosthetic does not insist (no automatic copying, every action operator-initiated, failures shown, never silent); behavioral trust (never overwrites, map edits are one appended line).
