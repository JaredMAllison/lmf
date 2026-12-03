# Household SOP reader: design

**Status:** draft for operator approval, 2026-11-26
**Feature:** `features/household` (LMF), branch `009-household-sop-reader`, stacked on `007-household-calendar`
**Instance context:** Pax Keep, the household extension vault (community-vault design §14, Marlin vault)

## Intent

Housemates should be able to **find and follow** the household's SOPs for **any reason** they need one (operator, 2026-11-26), without asking the seat holder. Today SOPs are markdown in `SOPs/`, readable only by someone who opens the repo, and written for the seat holder or a dispatched model (CLI flags, journal rules).

This is the **first page of the admin web surface**, the next item in the contained-system build order (container → documentation tooling → admin web surface → moot template → linker). Building the SOP reader as that surface's first page avoids running two web servers (operator chose this approach).

## Goals

1. **Searchable:** one search box over every SOP (operator).
2. **Separated by domain:** SOPs grouped under their domain (operator).
3. **Linkable:** every SOP and every step has a stable address that moot notes, the bulletin and the future pass-2 linker can point at (operator).
4. **Followable by a housemate:** each SOP opens with plain steps anyone can follow; the seat holder's technical detail sits below (drafter's proposal, not objected to).
5. **An SOP for updating SOPs** ships in the template (operator: "probably something we want too").

## Non-goals

- **No editing in the browser.** The markdown files stay the truth and stay workable by hand (marlin-adr-070). Changes go through the SOP-for-SOPs.
- **No logins.** Read-only, LAN-only, like the community-project board.
- **Not writing the household's real SOPs.** Information propagation, car maintenance, home maintenance and IT outages are the seat's writing work, done in the Pax Keep vault later. This build ships tooling, the template changes, and the SOP-for-SOPs only.
- **No other admin pages yet** (ledger, bills, events). Later work adds them to the same server.
- **No model in the loop.** Search is plain text matching. The linker is a separate later step.

## Anti-goals

- A reader that shows something different from the file. What a housemate sees must be what `SOPs/<name>.md` says.
- Links that break when an SOP is edited. Step links that silently point at the wrong step after renumbering are worse than no step links.
- Anything that names one person as the only one who can do an SOP (marlin-adr-070 compliance).

## Constraints

- **LMF doctrine:** generic feature code in the public LMF repo, **no house data** in it. Tests use the template or made-up SOPs.
- **No new dependencies.** The web server and markdown renderer use the Python 3.12 standard library (no web framework, no markdown library). Frontmatter is read with **PyYAML, which the `household` feature already requires** (`bills.py`, `events.py`, `config.py`), reusing the existing frontmatter split so values parse the same way everywhere *(drafter's call, builder check)*.
- **Runs on Gretchen now**; must move with the floor under marlin-adr-078 (proposed). No absolute paths in code; the vault path is an argument.
- **Port 7860**, bound `0.0.0.0` on the LAN (same exposure as the board on :7850). Read-only content.
- **Phone-first** layout (the board's precedent).

## Approaches

| Approach | Trade-off | Outcome |
|---|---|---|
| **A. Reader inside the admin web surface** (stdlib server reading `SOPs/` live) | One server to run; grows into the admin surface; no rebuild step | **Chosen** (operator) |
| B. Static site generated from the markdown | Simplest to host, but needs a rebuild after every edit and can't grow into the admin surface (two web things) | Rejected |
| C. No UI: Obsidian/repo plus printouts | Housemates read via bulletin and phone calendar, not the repo (design §10); fails "easy to find" | Rejected |

## Design

### 1. SOP file format (extends `SOPs/_sop-template.md`)

Frontmatter (new):

```yaml
---
title: Home maintenance
domain: home
updated: 2026-11-26
---
```

- `domain` groups SOPs. **Free text, not a fixed list** (the SOP list is open for Moot, so the domain list is too). The template's starting domains: `finances`, `calendar`, `information`, `vehicles`, `home`, `it`, `sops`. A missing `domain` shows under **Other**, never hides the SOP.
- `updated` is set by whoever edits it (the SOP-for-SOPs says so). It is shown, not trusted; git is the real history.
- `status` is optional; `retired` is the only value with an effect (§3).
- `title` falls back to the first `# ` heading, then the file name.

Body sections, in order:
1. `## For everyone`: numbered plain steps a housemate can follow. **New, first.**
2. `## Purpose` · `## Trigger` · `## Steps` · `## Files touched` · `## Command`: the existing five, now the seat holder's detail.

The two existing SOPs (`house-finances`, `calendar`) get `domain` frontmatter and a short `## For everyone` section. Their existing text is not reworded.

### 2. The SOP for updating SOPs: `SOPs/updating-sops.md` (domain `sops`)

- **For everyone:** if an SOP is wrong, missing or out of date, tell the seat holder (in person, Signal, or a moot item). You never need to edit it yourself.
- **Trigger:** an SOP is wrong or stale; a new recurring household job appears; Moot asks for one to be added or removed.
- **Citing an SOP:** write `SOPs/<name>.md`, or `SOPs/<name>.md#steps-3` for one step. Never paste a full web address into a note.
- **Steps:** the seat holder fixes an existing SOP directly, sets `updated`, and commits with a message saying what changed and why. **Adding or removing an SOP goes to Moot first** (marlin-adr-070: Moot governs the seat's SOP list). Removed SOPs get `status: retired` and stay in the folder (nothing is deleted). Never rename an SOP file, because its address is its file name.
- **Files touched:** `SOPs/*.md`.

### 3. The server: `python -m household serve --vault <path> [--host 0.0.0.0] [--port 7860]`

A new `serve` subcommand in the existing CLI, in its own module (`household/web.py`), so the admin surface lives in the feature that owns the data.

| Page | Shows |
|---|---|
| `/` | Admin surface home. For now: a link to SOPs, plus the search box |
| `/sops` | Every SOP grouped by `domain` (domains alphabetical, **Other** last), each with title and `updated` |
| `/sops?q=<text>` | Search results (below) |
| `/sop/<name>` | One SOP rendered: For everyone first, the rest below a "Details for the seat holder" divider |

**Search:** case-insensitive match of every query word against each SOP's title, domain and body. A SOP matches if it contains all the words. Ranked by title matches first, then by match count. Each result shows the lines that matched. *(Linear scan over all SOP text per query, O(total text). Fine for tens of SOPs; an index is not built until it is needed.)*

**Rendering:** a small markdown subset renderer: headings, paragraphs, numbered and bulleted lists, bold/italic, inline code, code blocks, tables, links. **Every piece of text is HTML-escaped.** Anything outside the subset shows as plain escaped text, never dropped (the anti-goal: never show something different from the file).

**Links:**
- An SOP's address is its **file name without `.md`**: `/sop/house-finances`. This is why the SOP-for-SOPs forbids renames.
- **How SOPs are cited in vault files** (moot notes, other SOPs, the bulletin source): as a **vault path**, `SOPs/house-finances.md#steps-4`. That works by hand, in Obsidian, and survives the host moving (Gretchen's IP changes; marlin-adr-078 moves the floor). The reader turns those into live links. **No host is ever written into a file.** Full URLs, when needed, are built at display time from an optional `sop_reader_url` key in `household.yaml`. This build uses it only to show a copyable full link; the bulletin and linker use it later *(drafter's call, builder check)*.
- Every heading gets an anchor from its text: `#for-everyone`, `#steps`.
- **Step anchors** use the section plus the step number: `#for-everyone-2`, `#steps-4`. Each step shows a small link icon that copies its address.
- ⚠️ Step numbers shift when steps are inserted. That is accepted for v1 and stated in the SOP-for-SOPs (prefer adding steps at the end, or link to the section). This is the one place a link can drift, and it is visible, not silent.
- `/sop/<name>` where no such file exists → a 404 page with a link back to `/sops`.

**Safety:**
- `<name>` must match an SOP file actually found in `SOPs/` (the file list), and is never joined into a path. This closes path traversal.
- Files starting with `_` or `.` are skipped (the template convention, as in bills and events).
- **Retired SOPs** (`status: retired`): hidden from `/sops` and search by default. A **Show retired** link brings them back, following the board's "Show archived". `/sop/<name>` still serves them, under a visible **Retired** banner, so old links keep working and no one follows a dead procedure by accident *(drafter's call, board precedent)*.
- GET only. Any other method → 405.
- **No content writes, ever.** The server holds no state; every request reads the files, so an edit shows on the next refresh.
- **Run log:** `serve` appends **one line at startup** to `Logs/household.log` (vault, host, port), keeping the README's "every command appends one JSON line" rule. It never logs requests *(drafter's call, builder check)*.

**Running it:** a systemd user unit in `features/household/systemd/` (the folder exists), same shape as the board's. `SETUP.md` gets a "SOP reader" section.

## Left to the builder

- Exact HTML and CSS (phone-first, legible, no external assets; match the board's plainness).
- The markdown renderer's internal structure, as long as the subset, escaping and fallback rules hold.
- Snippet length and highlighting in search results.
- Where the link icon copies to (clipboard API with a visible fallback).

## Testing

Real files, real HTTP. Start the server on a scratch vault from `init` in `tmp_path`; no mocks of the file system or the server.

- Grouping by domain, **Other** for missing domain, `_`-files skipped.
- Search: multi-word AND, case-insensitive, title-first ranking, snippet lines.
- `/sop/<name>`: For everyone shown first; anchors present for headings and steps.
- Escaping: an SOP containing `<script>` renders it as text.
- Unknown constructs render as escaped text, not dropped.
- Traversal: `/sop/..%2Fhousehold.yaml` and similar → 404, never file contents.
- Non-GET → 405.
- Live reload: edit a file, the next GET shows the change.
- Retired: hidden from list and search, shown with **Show retired**, page served with banner.
- Run log: exactly one startup line from `serve`, none per request.
- Vault-path links (`SOPs/x.md#steps-2`) inside an SOP render as live `/sop/x#steps-2` links.
- Template: `updating-sops.md` exists with domain `sops`; every template SOP has a `domain` and a `## For everyone` section.
