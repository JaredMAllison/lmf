# Session Map: design

**Feature:** `010-session-map` · **Status:** approved by the operator 2026-12-03 · **Date:** 2026-12-03

## Intent

An operator working with an assistant across a long session needs to know where the conversation has been, where it is, and what was left open. Today the assistant holds that in its working context ("Claude holds the map"), and it is lost when the chat is cleared, compacted, crashes, or the operator switches to a parallel chat. For an operator whose memory can't hold the thread, losing it means rebuilding it, or worse, not knowing that a thread was ever parked.

The session map moves the map out of the assistant's context and into a file in the vault. The map is **read, not reconstructed.**

Two earlier seeds asked for this in the instance vault ("make the session map a standard artifact", and "a live session record"). The trigger for this design was a context clear that lost unrecorded work, and the operator's ask for a cockpit display of "the current map" that any assistant can relay in chat.

### Vocabulary

**Session map** (or "the map" in conversation): the course of one chat: done, now, open, parked. This is distinct from the **State Map**, the day-scale system view (`marlin-adr-057`). The two must not be merged.

## Goals

- One map file per chat, in the vault, kept current by the assistant as the chat proceeds.
- Any assistant with vault file access can read, update, and relay the map. No particular vendor, runtime, or service is required.
- A new chat offers to continue an open map, asking **once**.
- Open threads don't die with the day: a closing sweep turns them into inbox lines or tasks.
- The cockpit can display the maps; it is a view, never the source.

## Non-goals

- Transcripts, transcript search, or semantic digests (separate work: transcript archive and index).
- A map of the operator's day or system state (that is the State Map).
- Multi-operator sharing. Each operator's maps live in their own vault/instance.

## Anti-goals (failure even if it technically works)

- **The map becomes the operator's chore.** The operator never has to write or format the map.
- **Startup nags.** More than one question at chat start, or asking when there is nothing to continue.
- **The map invents.** Lines record what happened or was decided in the chat; they are not interpretation. Operator decisions are quoted verbatim where wording matters.
- **A pile that is never swept.** Parked lines accumulating across days with no decision point.
- **Cockpit dependency.** If the map only works when a service is running, it has failed.

## Constraints

- **Flat file, Markdown, Obsidian-readable** (flat-file storage doctrine). The operator can open the map in Obsidian and read it as-is.
- **Lowest capability floor:** an assistant that can edit a file can maintain the map. No shell, CLI, or API is required.
- **Parallel chats** must never write to the same file.
- **Public framework repo:** this feature ships the convention, the parser, and docs. Map contents live only in an instance vault, never in this repo.

## Approaches considered

| | Approach | Trade-off |
|---|---|---|
| **A (chosen)** | Plain Markdown file with fixed sections, edited directly by the assistant per a written convention | Lowest floor, Obsidian-native, fits the vault schema. Risk: an assistant forgets to update it. |
| B | Same file, written through a small CLI (`map add parked "…"`) | Always well-formed. Requires shell access and a learned command; raises the floor for exactly the less capable assistants this serves. |
| C | Structured data file (JSON lines) | Easiest to parse. Unreadable in Obsidian; loses the human-legible record. |

Operator chose **A**: *"A. Markdown. Fits my schema. And yea, this is LMF."*

## Decided by the operator

1. **A common file in the vault is the source, not the cockpit.** The cockpit need not be running; any assistant with vault access can manipulate the file. A chat-start convention loads it.
2. **One map per chat, sequenced per day:** `YYYY-MM-DD-01`, `-02`, … (*"If I open up parrallel chats, we get sequenced chats per day date01 date02."*)
3. **Chat start:** if open maps exist, the assistant lists them one line each and asks once whether to continue one or start new; otherwise it starts silently. (*"Informed consent once. Clean."*)
4. **End of day:** the closing ritual sweeps open lines out of the day's maps; maps then become fixed records and the next day starts empty.
5. **Markdown (approach A), as an LMF feature.**

## The file

**Location:** instance-configured map directory. Marlin's instance: `System/SessionMaps/`.

**Name:** `YYYY-MM-DD-NN.md`: the date the chat started, and the next free two-digit sequence number for that date.

**Shape:**

```markdown
---
map: 2026-12-03-03
type: session-map
status: open            # open | closed
started: "2026-12-03 13:15"
updated: "2026-12-03 14:05"
assistant: Claude Code  # who is writing; a continued map may list several
author: <assistant display name>
---

## Done
- 13:46 Picked an approach for the import

## Now
- Writing the import tests

## Open
- Confirm the file format with the vendor (waits: their reply)

## Parked
- Rename the old folder (waits: nothing)
```

**Line grammar:** `- HH:MM <text>` in Done; `- <text>` in Now; `- <text> (waits: <what>)` in Open and Parked. Wikilinks to vault notes are encouraged. Exactly these four `##` headings, in this order. Anything else in the body is ignored by the parser and preserved.

**Section meanings:**
- **Done:** completed or decided in this chat. Append-only.
- **Now:** what the chat is on at the moment (usually one line).
- **Open:** live threads that need the operator or an event; each says what it waits on.
- **Parked:** deliberately set aside; it can wait indefinitely, and says what (if anything) brings it back.

## Behavior (the convention)

**Chat start.**
1. List maps with `status: open` (any date, newest first; see Claude's calls).
2. None → create `<today>-01` (or the next free number) silently.
3. One or more → one line each (`-02: <Now line> · <n> open`), then one question: continue which, or new? The answer binds the chat to that file for its life.

**During the chat.** The assistant updates the map at the moment something is done, decided, opened, or parked, and moves the Now line when focus changes. Updates are small edits, not rewrites. `updated:` is refreshed on each edit.

**On request.** "Show me the map" / "where are we" → the assistant reads the bound file and relays it in chat in the done → now → open → parked order, short lines.

**After a clear or crash.** The next chat's start step offers the map; continuing it restores the thread.

**Closing sweep** (instance closing ritual):
1. Read all `status: open` maps.
2. Show their Open and Parked lines together as one list.
3. **Default:** all lines go to the inbox verbatim, tagged with the map id, in one batch on one confirmation. The operator may promote a few (the closing ritual's existing three-or-four cap) to tasks instead, or drop any.
4. Set each map `status: closed`. Closed maps are records; they are never reopened or edited.

## Parts and order

1. **Convention:** the rules above, written into the instance's vendor-agnostic startup doc (`VAULT.md`) and the feature docs. Usable immediately with no code.
2. **Claude Code adapter:** a `SessionStart` hook that lists open maps into the session's context so the start step happens without relying on the model's memory of the rule.
3. **Closing sweep:** an added step in the instance closing ritual (Marlin: `/marlin-close`).
4. **Cockpit view:** the cockpit reads the map directory and renders it (read-only). Ships last; parts 1–3 are useful without it.

Parts 1–3 first, then 4.

## Claude's calls (operator may override)

- **Name:** "session map" (from the earlier seed), keeping "State Map" separate.
- **Location** `System/SessionMaps/` in Marlin, next to `System/SessionRecall/`.
- **Start step lists open maps of any date, not just today's.** If a closing sweep is missed, yesterday's open maps still surface instead of silently aging out. Normally the sweep closes them, so in practice it's today's.
- **A chat that runs past midnight keeps its file.** The date is the start date.
- **Sweep default is inbox, not per-line decisions.** This keeps the closing ritual's bounded residue sweep intact; the inbox is the existing buffer for undecided things.
- **Binding survives compaction.** The assistant's memory of "which file am I writing" can be lost to compaction. Where the adapter knows a session id, it's appended to a `sessions:` list in the map's frontmatter, and the start hook matches on it, so a compacted or resumed session finds its own map without asking.
- **Numbering race:** a new map file is created with exclusive create (fail if exists, then try the next number), so two chats starting at once can't take the same number.
- **Two chats continuing the same map** is allowed (the operator chose it). The start-step line shows `updated:` so a map that is live elsewhere is visible before it's picked.
- **Sweep inbox line format:** `- YYYY-MM-DD HH:MM — [map YYYY-MM-DD-NN] <text> (waits: <what>)`, the inbox's existing timestamped-line shape plus a source tag.
- **No forgot-to-update reminder hook yet.** Seeded instead: add one if maps are observed going stale during chats.
- **`AGENTS.md` does not exist in the Marlin vault** though the vault's `CLAUDE.md` names it. The convention goes in `VAULT.md`; whether to create `AGENTS.md` is out of scope.

## Left to the builder

- Parser implementation and where it lives in `features/`; tolerant parsing (unknown content preserved, malformed lines shown raw rather than dropped).
- Hook script details and output format.
- The cockpit's visual treatment (holotable window, tile, or layer) and endpoint shape.
- Tests: parser round-trip, numbering under parallel creation, start-step listing, sweep producing correct inbox lines and closing maps.

## Related

- Instance seeds: "Make the session map a standard artifact" (2026-08-15), "Design: a live session record" (2026-10-01).
- `marlin-adr-057` (State Map: the other "map"), `marlin-adr-080` (holotable), `marlin-adr-066` / `marlin-adr-067` (transcript archive and index; maps are clean input for it later).
