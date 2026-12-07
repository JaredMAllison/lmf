# Session map: a staleness check (short design)

Date: 2026-12-07. Status: approved by the operator 2026-12-07 ("Yea, write it up and build it").
Refines `docs/superpowers/specs/2026-12-03-session-map-design.md`, which seeded this:
*"No forgot-to-update reminder hook yet. Seeded instead: add one if maps are observed going stale
during chats."* That was observed: a map went about a day behind its chat, the gap opening across a
context compaction.

## Intent

The map is written only when the assistant remembers to. Compaction erases that memory and nothing
restores it. Turn remembering into a check: when the map is behind the work, say so in one line, in
the assistant's context, within one turn.

## Approaches

1. **A check run on every operator prompt** (chosen): compare the map file's last write with commits
   made since in the instance repo; print one line only when it is behind. Mechanical, silent when
   current, works for any assistant whose adapter can run a command per turn.
2. Write "Done" automatically from commit subjects. Rejected for now: commit subjects are the
   assistant's words about its own work, and the map's value is the parked/intent layer that only
   the conversation holds; auto-lines would bury it.
3. A timer reminder regardless of work. Rejected: nags when nothing happened.

## Design

- New subcommand `check` (reads optional hook JSON on stdin, like `start`). Options:
  `--repo PATH` (default: the repository containing `--dir`), `--stale-minutes N` (default 30).
- Finds the map bound to the hook's `session_id`. No session id, or no bound map: prints nothing.
- **Behind** = the map file was last written at least N minutes ago **and** the repo has at least one
  commit (committer time) after that write. Then it prints one line:
  `Session map <id> last written HH:MM (N min ago); K commits since: <subject>; <subject>; … Bring it up to date.`
  At most 5 subjects, each cut to 70 characters.
- `start` appends the same line when it continues a bound map, which covers compaction.
- Never fails a session: any error prints `Session map check: unavailable (<reason>)` and exits 0.
- The instance wires `check` as a per-prompt hook (Claude Code: `UserPromptSubmit`; its stdout
  reaches the assistant's context).

## Left to the builder

Output wording within the one-line form; how git is invoked (subprocess, `git log --since`).
