# Session map

One Markdown file per chat that records where the conversation has been, where it is, and what was left open. The assistant keeps it as the chat goes, so "where are we?" is **read, not reconstructed**. It survives a cleared context, a compaction, a crash, or switching to a parallel chat.

This is the **session map**, the course of one chat. It is not the State Map (the day-scale system view); keep the two separate.

Design: `docs/superpowers/specs/2026-12-03-session-map-design.md`.

## The convention (any assistant)

Any assistant that can read and edit files in the vault can keep a map. No service has to be running.

### The file

- **Where:** the instance's maps directory (set per instance, e.g. `System/SessionMaps/`).
- **Name:** `YYYY-MM-DD-NN.md`: the date the chat started, plus the next free two-digit number for that date. Parallel chats get their own numbers.
- **Shape:**

```markdown
---
map: 2026-01-02-01
type: session-map
status: open
started: "2026-01-02 09:00"
updated: "2026-01-02 10:15"
assistant: <assistant name>
author: <assistant name>
sessions: [<session id>]
---

## Done
- 09:40 Picked an approach for the import

## Now
- Writing the import tests

## Open
- Confirm the file format with the vendor (waits: their reply)

## Parked
- Rename the old folder (waits: nothing)
```

### Lines

| Section | Line shape | Meaning |
|---|---|---|
| Done | `- HH:MM <text>` | Completed or decided in this chat. Append only. |
| Now | `- <text>` | What the chat is on right now, usually one line. |
| Open | `- <text> (waits: <what>)` | Live thread that needs the operator or an event. |
| Parked | `- <text> (waits: <what>)` | Deliberately set aside; says what, if anything, brings it back. |

Use exactly these four headings, in this order. Other text in the file is kept but not read. Record what happened; quote the operator's decisions verbatim where the wording matters. Don't interpret.

### Behavior

1. **Chat start.** List open maps. If there are none, start a new map silently at the first substantive exchange. If there are some, show one line each and ask the operator **once**: continue one, or start new? The chat then writes to that file for its whole life.
2. **During the chat.** Update the map the moment something is done, decided, opened, or parked, and move the Now line when focus changes. Make small edits, not rewrites, and refresh `updated:`.
3. **On request.** "Show me the map" / "where are we": read the file and relay it in chat, done → now → open → parked, in short lines.
4. **Day close.** The closing ritual runs the sweep: every Open and Parked line goes to the inbox verbatim, tagged with its map, on one confirmation. With `--vault`, a line that wikilinks a note that exists stays out: its thread already lives in that note. A line whose links don't resolve is still swept, so a typo never drops a thread. The operator may promote a few to tasks or drop some first. All open maps are then closed, and closed maps are never edited again.

## The script

`session_map.py` is standalone and standard-library only. Run it from the framework's `main`, with no install:

```sh
f=$(mktemp -d)/session_map.py && git -C <lmf checkout> show main:features/session_map/session_map.py > "$f" && python3 -I "$f" --dir <maps dir> <command>
```

| Command | Does |
|---|---|
| `start [--ignore PATH]…` | Prints chat-start context for the assistant. Reads optional hook JSON (`session_id`) on stdin. Always exits 0. |
| `new --assistant NAME [--session-id ID]` | Creates the next map for today and prints its path. |
| `bind MAP_ID --session-id ID` | Binds this chat to an open map. Exits 2 on a bad id or a missing/closed map. |
| `check [--repo PATH] [--stale-minutes N] [--ignore PATH]…` | Per-prompt hook. Reads hook JSON (`session_id`) on stdin. If the map bound to that session was last written at least N minutes ago (default 30) **and** the repo has commits or uncommitted file changes since, prints one line naming them (changes only in the maps directory or an `--ignore` path don't count; deleted files aren't seen; at most 200 commits read); otherwise prints nothing. Always exits 0. `start` appends the same line when it continues a bound map (covers compaction). |
| `items [--vault ROOT]` | Lists open lines for the sweep: `N. [MAP_ID] (Open\|Parked) text`, then `fingerprint: <hash>`. With `--vault`, lines linking an existing note are left out. |
| `sweep --inbox PATH --expect HASH [--skip 1,3] [--vault ROOT]` | Appends all lines except the skipped ones to the inbox and closes the maps they came from. Refuses (exit 2) if the lines changed since `items` printed that fingerprint. |

Global options: `--dir` (required), `--lmf PATH` (framework checkout used in the commands `start` prints; default `~/git/lmf`), `--now "YYYY-MM-DD HH:MM"` (clock override, for tests).

The script only creates maps, edits frontmatter, lists, and sweeps. It never rewrites a map's body; the assistant owns the body.

### Safety

- Map ids and session ids are validated with full-string patterns before they touch a path or the frontmatter. This blocks path traversal (`../`) and frontmatter injection (newlines).
- Header values are written as safe YAML: anything YAML would misread is written as a quoted JSON string, and an assistant name with line breaks or control characters is refused.
- Obsidian's one-item-per-line lists in the header are read and rewritten correctly.
- `python3 -I` (isolated mode) plus a fresh `mktemp -d` folder: Python normally imports from the script's own folder first, so a planted `json.py` next to the script in a shared temp folder would run as code. Isolated mode closes that.
- New maps use exclusive create, so two chats starting at once can't share a number.
- The sweep checks the fingerprint, so numbers chosen from `items` can't land on different lines if a parallel chat edits a map in between. It closes only the maps it read.
- One unreadable map file is skipped, not fatal.
- The inbox is only appended to. Lines are written before maps close, so a crash can duplicate a line but never lose one.
- `check` runs `git log` and `git status` only (read-only, 10 s timeout) and, like `start`, catches every error and exits 0.
- `start` catches every error and exits 0, so a broken map can't block a session from starting.

## Claude Code adapter

Add a `SessionStart` hook (no matcher, so it runs on startup, resume, clear, and compact). It uses a temp file rather than a pipe, so the hook's JSON stays on stdin, and `python3 -I` so nothing beside the script can be imported:

```sh
f=$(mktemp -d)/session_map.py && git -C "$HOME/git/lmf" show main:features/session_map/session_map.py > "$f" && python3 -I "$f" --dir "<vault>/System/SessionMaps" start; exit 0
```

Add a `UserPromptSubmit` hook for the staleness check (its stdout reaches the assistant's context; it prints nothing while the map is current):

```sh
d=$(mktemp -d) && f="$d/session_map.py" && git -C "$HOME/git/lmf" show main:features/session_map/session_map.py > "$f" && python3 -I "$f" --dir "<vault>/System/SessionMaps" check; rm -rf "$d"; exit 0
```

Add `--ignore PATH` to both hooks for files that change without the chat doing it, such as an inbox other programs write to.

A compacted or resumed chat keeps its session id, so it finds its own map without asking. A cleared chat gets a new id, so it's offered the open maps.

## Instance setup

- [ ] Choose the maps directory and create it.
- [ ] Add the convention (above) to the instance's vendor-agnostic startup doc (e.g. `VAULT.md`), so non-Claude assistants follow it too.
- [ ] Claude Code: add the `SessionStart` hook, and the `UserPromptSubmit` hook for `check`.
- [ ] Add the sweep to the instance's closing ritual: `items` → operator decides → `sweep --expect <fingerprint> --skip …`.
