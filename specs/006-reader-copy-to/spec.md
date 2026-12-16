# Feature Specification: Reader "Copy to" (clipboard, Outbox, session map, Inbox)

**Feature Branch**: `006-reader-copy-to` (spec, LMF) · `feat/reader-copy-to` (code, cockpit)
**Created**: 2026-12-15
**Status**: Approved by the operator 2026-12-15 (~22:30: *"And yes. Build my beautiful emergence."*)

**Input (2026-12-15)**: Operator, using the holotable from a second machine through the WireGuard tunnel: *"Can we get a "Copy to: _" for the reader? Clipboard. Outbox. Etc?"* Then: *"I think it would be contextual."* and *"build the copy to feature. This feels like a LMF thing."*

**Trigger (witnessed)**: the same evening, text could not be copied out of Spellbook (ttyd). Twice, commands meant for another machine were staged as Outbox notes and copied from the Reader instead. The Reader became the copy surface by accident; this makes it one on purpose.

**Operator decisions (2026-12-15, ~22:00–22:20)**:
1. Contextual by destination. Clipboard and Outbox carry the note; map and Inbox carry a link plus the operator's words.
2. Clipboard copies the note body without frontmatter.
3. A selection replaces the whole note for Clipboard and Outbox.
4. Outbox asks for a `destination`.
5. Inbox entries are verbatim and timestamped; the link is the only thing the system adds. A selection rides along as a quoted excerpt, kept apart from the operator's words.
6. Map ignores the selection. Always link plus entry.
7. Map goes to the session's open map; if several are open, ask which.
8. **The cockpit may append exactly one line to an open map, never editing existing lines.** This amends the session-map Reader design (cockpit `docs/superpowers/specs/2026-12-11-session-map-reader-design.md`), which had the cockpit only read maps.
9. The map line lands in **Open**.

**Governing decisions**: `marlin-adr-056` (inbox entry contract: one line; multi-line text to `Inbox/`) · `marlin-adr-080` (the holotable) · `marlin-adr-045` (write scope is a property of each surface) · `marlin-adr-047` (authorship tracks the writer) · `lmf-adr-026` (one canonical file, no copies; see Outbox note under Assumptions). Covenant terms 4 (the system is the floor) and 5 (the prosthetic does not insist).

**Scope**: a COPY TO control in the Reader's note view; the four destinations; one cockpit POST route for the three server-side destinations. **Stretch, not in this build**: Copy to → **Email**, sent as Marlin or as Jared (operator, 2026-12-15: *"This might be a stretch goal: Copy to: Email (Marlin or Jared outgoing)."*). Sending mail is outward-facing and needs its own design: which accounts, recipient entry, an explicit confirm before send. **Out of scope**: per-code-block copy buttons (separate, smaller feature); copying from the vault browser or session-map pages; Spellbook's own clipboard problem (Marlin `Tasks/spellbook-copy-paste.md`).

## User Scenarios & Testing *(mandatory)*

### User Story 1: Copy a note to the clipboard (Priority: P1)

The operator opens a note in the Reader, chooses COPY TO → Clipboard, and pastes it elsewhere (another machine's terminal, a chat).

**Why this priority**: the trigger case. No server change; smallest slice with the most use.

**Independent test**: open an Outbox note with frontmatter and code blocks; copy; the clipboard holds the body only, byte-identical to the file after the frontmatter.

**Acceptance scenarios**:
1. **Given** a note with YAML frontmatter, **when** copied with nothing selected, **then** the clipboard holds the body without the frontmatter block, and a brief "copied" confirmation shows.
2. **Given** text selected inside the Reader, **when** copied, **then** the clipboard holds exactly the selection.
3. **Given** the browser refuses clipboard access, **then** the Reader says so plainly. It never claims a copy that did not happen.

### User Story 2: Send a note, or part of it, to the Outbox (Priority: P2)

COPY TO → Outbox asks for a destination, then writes a new Outbox note holding the content, with a link back to the source.

**Independent test**: send a note to Outbox with destination "Workstation: PowerShell"; a new `Outbox/` file exists with `type: outbox`, that destination, `status: pending`, the source body, and a `Copied from [[source]]` line.

**Acceptance scenarios**:
1. **Given** no selection, **when** sent, **then** the Outbox note's body is the source body (frontmatter dropped).
2. **Given** a selection, **then** the Outbox body is the selection.
3. **Given** an Outbox file of the same name already exists, **then** a new name is chosen. Nothing is overwritten.
4. **Given** an empty destination, **then** the send is refused with a message; nothing is written.

### User Story 3: Note a note on the Inbox (Priority: P2)

COPY TO → Inbox asks for the operator's words, then captures an Inbox entry under the inbox contract: the operator's words, the link, and (if text was selected) the selection as a quote.

**Independent test**: with a selection and a one-line entry, Inbox.md gains one stub line and `Inbox/` gains one payload whose first line is the operator's entry, followed by the link and the quoted selection.

**Acceptance scenarios**:
1. **Given** no selection and a one-line entry, **then** Inbox.md gains exactly one line: `- [YYYY-MM-DD HH:MM] <entry> ([[path]])`.
2. **Given** a selection, **then** the capture is multi-line, so it goes to an `Inbox/` payload (ADR-056), first line the operator's entry, then `From [[path]]:` and the selection as a `>` blockquote.
3. **Given** an empty entry, **then** the capture is still allowed (the link alone, or link plus quote): the operator may only want the pointer.
4. **Given** the write fails, **then** the Reader shows the failure. A capture the operator believes was held but wasn't is the costliest failure (existing contract).

### User Story 4: Put a note on the session map (Priority: P3)

COPY TO → Map asks for the operator's words, then appends one line to the Open section of the session's open map. Selection is ignored.

**Independent test**: with one open map, send a note; the map file gains exactly one line in `## Open`, `- <entry> [[path]]`; every other byte unchanged.

**Acceptance scenarios**:
1. **Given** exactly one open map, **then** the line goes there without asking.
2. **Given** several open maps, **then** the operator picks one (newest first) before sending.
3. **Given** no open map, **then** Map is unavailable with a reason; nothing is written.
4. **Given** the chosen map closed or vanished between picking and sending, **then** the write is refused with a message.
5. **Given** the map has no `## Open` heading, **then** the write is refused. The cockpit never restructures a map.

### Edge Cases

- A note path outside the vault, a dot path, or a non-`.md` target: refused (same guards as `/api/vault/read`).
- Entry or destination containing line breaks: for the map, refused (one line only); for Outbox `destination`, refused; for Inbox, allowed (handled by the contract).
- Very large selections: capped by the POST size limit; refused with a message, never truncated silently.
- The note changes on disk between opening and copying: server-side destinations read the file fresh; the clipboard uses what the Reader shows.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: The Reader's note view MUST offer a COPY TO control with four destinations: Clipboard, Outbox, Map, Inbox. Not shown on the vault browser or session-map pages.
- **FR-002**: Clipboard MUST copy the note body without frontmatter, or the current selection if text inside the Reader is selected, client-side.
- **FR-003**: Outbox, Map and Inbox MUST go through one cockpit POST route (`/api/reader/copy`) under the existing POST guards (JSON only, same-origin).
- **FR-004**: The server MUST read the source note itself for Outbox content, applying the `/api/vault/read` path guards.
- **FR-005**: Outbox MUST write a new `Outbox/<slug>-<YYYY-MM-DD>.md` with frontmatter `title`, `type: outbox`, `destination`, `created`, `status: pending`, `author` (the operator), and a `Copied from [[path]]` line; never overwrite.
- **FR-006**: Inbox MUST use the cockpit's existing `append_capture` (ADR-056 contract) with the operator as author; the system adds only the link and, when given, the quoted selection.
- **FR-007**: Map MUST append exactly one line, `- <entry> [[path]]`, at the end of the `## Open` section of the chosen map, only if that map's status is open; it MUST NOT change any other byte.
- **FR-008**: Every server destination MUST report success or a specific failure to the Reader, which MUST show it.

### Key Entities

- **Copy request**: destination, source note path, optional selection, optional entry (map/Inbox), optional destination label (Outbox), optional map id.
- **Session map**: existing; the cockpit gains one write, append-to-Open.

## Success Criteria *(mandatory)*

- **SC-001**: Copying a note to another machine takes two clicks and a paste, no Outbox staging.
- **SC-002**: A note reaches the Inbox or map with the operator's words in under 15 seconds, without leaving the holotable.
- **SC-003**: No copy action ever modifies the source note or any existing line of a map, Inbox or Outbox note (verified by tests comparing bytes).

## Assumptions

- **Outbox copies are snapshots, not drifting duplicates.** `lmf-adr-026` forbids copies of canonical files. An Outbox note is a delivery record of what was sent at a moment, with a link back to the canonical note, so it is a record, not a second canonical copy. Flagged for the operator.
- The holotable is served over HTTPS, so the browser clipboard API is available. A client where it is not gets the plain failure message.
- Only the full operator cockpit offers COPY TO; write scope per surface follows `marlin-adr-045`. There is one operator cockpit running today.
- The amendment to the 2026-12-11 session-map Reader design (decision 8) is recorded in that design doc in the cockpit repo as part of this work.
