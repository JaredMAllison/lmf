# Community Project Board — Design

**Date:** 2026-11-17
**Status:** draft, awaiting operator approval (builder check done)
**Feature:** `features/community-project/` (branch `008-community-project`)
**Drafted by:** Claude von Marlin

> ⚠️ This repo is **public**. Nothing in this document, the code, or the tests names a real
> household, member, landlord, or address. Instance data (roster, seed project, change log) lives
> in a data directory **outside the repo**.

## 1. Intent

A shared household has a goal with a deadline (the motivating case: a landlord inspection in two
days). Work stalls in a specific, repeatable way: **"I didn't know what to do, and no one was
around."** The knowledge of what's left, who has what, and what's been checked lives in people's
heads and in moot notes, so someone who has time and is alone in the house can't act.

The **Community Project board** is a web page, hosted on the house server, that anyone in the house
opens on their phone. It shows the project as a heads-up display of tiles: what's left, what's
unclaimed, which areas pass, what's undecided, what's needed. Anyone can edit anything. Every edit is
recorded with who made it.

**Success:** a housemate alone at home opens the page and within seconds finds something unclaimed
they can start, without asking anyone.

## 2. Goals, non-goals, anti-goals

**Goals**
- Phone-first; works on desktop too.
- One board per project; several projects can exist side by side.
- Name picked on first open (honor system), remembered on that device, changeable.
- Everyone can create, edit, claim, complete, and review.
- A change log of who changed what, on which tile, viewable from the page.
- Areas pass by **peer review**: any number of reviews; **≥1 passing review** required; **no one
  can review an area in which they claimed a task.**
- Live-ish: other people's edits appear within a few seconds without reload.

**Non-goals (v1)**
- Real authentication or per-user permissions. LAN is the trust boundary.
- Notifications / push of any kind (Marlin is pull; `marlin-adr-022`).
- A separate "Community Event" format. Events stay event notes per `marlin-adr-069`; the board
  shows the deadline, it does not own the event.
- Generating the house bulletin (that is the `household` feature's job).
- Creating new projects from the UI (v1 creates them from a seed file via CLI).

**Anti-goals** — it fails even if it works if:
- It shows a per-person "behind" / "hasn't done anything" view. The board reports what's covered
  and what's open, never who is lagging (same rule as the household bulletin).
- Anything is silently lost: an edit overwritten by a concurrent edit, or an item deleted with no
  record.
- It needs an account, an app install, or more than one tap to get from opening the page to seeing
  what's unclaimed.

## 3. Constraints

- Hosted on the house server; reachable on the LAN (and remotely only via the existing VPN).
- No paid services. No new runtime dependencies: Python 3.12 stdlib server (same pattern as the
  cockpit), one static HTML/JS/CSS page, no build step.
- Must be usable from cheap Android and iOS phones on a narrow screen.
- Built as a generic LMF feature (`feedback_lmf_build_doctrine`); instance specifics are data.
- Deadline pressure: the first instance must be usable the same day it's built.

## 4. Approaches considered

| # | Approach | Trade-off |
|---|---|---|
| **1 (chosen)** | Small stdlib Python service + single phone-first page. One JSON file per project, an append-only JSONL change log, clients poll. | Zero dependencies, mirrors the cockpit, fastest to ship. Data is JSON rather than markdown notes, but the format is readable and convertible. |
| 2 | Each item a markdown note in a community-vault folder; change log via git commits. | Closest to files-as-truth (`marlin-adr-001`, `marlin-adr-069`), but the community vault doesn't exist yet, it's slower to build, and concurrent writes are awkward. |
| 3 | Off-the-shelf board (Kanboard, Vikunja). | Requires accounts, can't express the review rule, reads as a tracker rather than a HUD. |

**Operator picked 1** (2026-11-17). Approach 2 remains the migration path once the community vault
exists: the JSON shape is designed to map one item → one note.

## 5. What the operator decided

- Paradigm: **Community Project** only (Option A). No separate Event or Bulletin board.
- Tiles include **Tasks, Reviews, Open Questions**, plus additional useful tiles (see §6).
- **Name on opening** the page.
- **Everyone can edit** all tiles.
- **A change log** of who changed what on which tile, viewable from the page.
- **Reviews:** other members check off areas; any number of reviews; **1 passing review required**;
  **no one reviews tasks they claimed themselves.**
- **Phone-friendly** version required.
- Build approach 1.

## 6. Design

### 6.1 Concepts

- **Project** — title, deadline (local date-time), roster (suggested names), and items.
- **Area** — a physical or logical zone (e.g. "Living room", "Front yard"). Tasks belong to an area
  (or to none). Areas carry reviews and a pass state.
- **Task** — a piece of work: text, optional area, `claimed_by`, `status` (`open` / `done`),
  `done_by`.
- **Review** — on an area: `by`, `verdict` (`pass` / `fail`), optional note, timestamp.
- **Question** — text, asked_by, answers (list of `{by, text}`), `resolved` flag.
- **Supply** — something needed: text, `status` (`needed` / `got`), `got_by`.
- **Note** — free text for the Logistics tile (who's home, pets, who walks the inspector through).

Every item has `id`, `created_by`, `created_at`, `updated_at`, and `archived` (bool). **Nothing is
ever hard-deleted**; "delete" archives, and archived items are hidden behind a toggle.

### 6.2 Pass rule (Reviews)

- A member **may not review an area if they have claimed any task in that area** (current or past
  claim, including tasks since unclaimed? → see §8, builder's call recorded there). The server
  enforces this; the UI hides the review button for them and says why.
- An area is **passing** when it has at least one `pass` review **and** no `fail` review newer than
  its most recent `pass`. (Drafter's call: a later fail means someone saw a problem after the pass;
  the area goes back to not-passing until someone passes it again. All reviews remain visible.)
- **Reviews are closed until every (non-archived) task in the area is done** (operator, 2026-11-17,
  Option A). Adding a task to the area, reopening one, or restoring an archived open one **clears the
  pass**: earlier reviews stay visible but are marked superseded and stop counting. ✅ means
  "finished, and someone else checked it."
- An area with no tasks can still be reviewed.

### 6.3 Tiles (in phone order, top to bottom)

1. **Header (sticky):** project title, countdown to deadline, "You are: <name>" (tap to change),
   Log button.
2. **Pick One** — open, unclaimed tasks, oldest first. One tap: "I'll do it" (claims). This tile is
   the answer to "I didn't know what to do."
3. **Areas / Reviews** — each area with its task progress (`3/5 done`), owner of tasks, pass state
   (✅ passing / ⏳ needs review / ❌ failed review), and a Review button.
4. **Tasks** — all tasks grouped by area: claim / unclaim / done / reopen / edit / archive / add.
5. **Open Questions** — ask, answer, resolve.
6. **Supplies Needed** — add, mark got.
7. **Logistics** — free notes for the day itself.

On desktop the tiles flow into a multi-column grid; on phones they stack in one column, each
collapsible, collapse state remembered per device.

### 6.4 Identity

- First open shows a full-screen picker: roster names as big buttons, plus "Someone else" (text
  field). Stored in `localStorage` (wrapped in try/catch; if storage fails the picker shows on each
  load).
- Every write request carries the name; the server rejects writes with no name.
- **Honor system.** Anyone can pick any name. Stated plainly in the UI footer. The review rule is
  enforced against the name chosen, so it is a guard against accidents, not against lying.

### 6.5 Change log

- Every successful write appends one JSON line to `<data>/<project>.log.jsonl`:
  `{at, who, tile, item_id, action, before, after}`.
- Log view: newest first, filter by tile and by person, human-readable lines ("bob claimed
  *Mop floor* · 2:14 PM"), with before/after on expand.
- The log is append-only; there is no API to edit or delete it.

### 6.6 Server

- `python3 -m community_project serve --data DIR --port 7850 --host 0.0.0.0`
- Stdlib `http.server` with `ThreadingHTTPServer`; one process-wide lock around read-modify-write.
- **Operation-based writes**, never whole-board writes:
  `POST /api/projects/<id>/ops` with `{who, op, args}` — ops: `add`, `edit`, `archive`, `restore`,
  `claim`, `unclaim`, `complete`, `reopen`, `review`, `answer`, `resolve`. Two simultaneous taps are
  two ops; both apply.
- Each project has a monotonically increasing `version`. `GET /api/projects/<id>?since=N` returns
  `304`-style "unchanged" or the full board. Clients poll every 5 s while visible (paused when the
  tab is hidden).
- Saves are atomic: write temp file, `fsync`, `os.replace`.
- `GET /api/projects` lists projects; `GET /api/projects/<id>/log` returns the log.
- `python3 -m community_project new --data DIR --seed seed.json` creates a project from a seed.

### 6.7 Security (LAN, no auth)

- **XSS:** all user text rendered with `textContent`, never `innerHTML`. Strict
  `Content-Security-Policy` (`default-src 'self'`), no inline script.
- **Path traversal:** project ids must match `^[a-z0-9-]{1,64}$`; file paths are built only from
  validated ids.
- **Input limits:** request body ≤ 16 KB; text fields ≤ 500 chars; names ≤ 40 chars.
- **Errors:** generic JSON error messages; no stack traces to clients.
- **Exposure:** listens on the LAN; reachable remotely only over the VPN. No port forwarding.
- **Known accepted risk:** anyone on the LAN can write as anyone. Mitigated by the log, not
  prevented.

### 6.8 Layout of the feature

```
features/community-project/
  README.md
  community_project/
    __main__.py      CLI: serve, new
    model.py         pure data + op application + pass rule (no I/O)
    store.py         load/save/atomic write/log append (I/O only)
    server.py        HTTP routing, validation, limits
    static/index.html, app.js, app.css
  examples/seed.example.json   generic example (no real names)
  tests/             model, store, server (real HTTP against a temp dir)
```

Instance data dir (outside the repo) holds the real seed, project JSON, and log.

### 6.9 Deployment (instance)

- systemd user service `community-project.service` on port 7850.
- The first project is seeded from the household's latest moot notes (areas and tasks), deadline =
  inspection date.

### 6.10 Builder-check resolutions (drafter's calls, 2026-11-17)

- **Seed:** the first project's `seed.json` is written by hand (by the assistant) from the moot
  notes. No moot-note parser in v1.
- **Concurrent edits:** every item carries a `rev`. `edit`, `archive`, `restore` and `review` ops
  include the `rev` the client saw; if it no longer matches, the server returns `409` with the
  current item and the client shows "Someone just changed this. Here's the latest." Nothing is
  overwritten silently. `claim` on an already-claimed task is also `409`.
- **Who can't review:** anyone who is or was the claimer **or** the completer (`done_by`) of any
  task in the area. Completing an unclaimed task auto-claims it to the completer first (logged as
  two ops).
- **Landing:** each project has its own URL (`/p/<id>`). `/` redirects to the project with the
  nearest future deadline; a small "other projects" link sits in the header.
- **Correcting reviews and answers:** they can be archived like any item (logged). Archived reviews
  don't count toward the pass rule.
- **Names:** compared after trimming whitespace and case-folding; displayed as first entered.

## 7. Testing

- **model:** every op; pass rule (no reviews, one pass, pass then fail, fail then pass); self-review
  refusal; archive/restore; unknown op rejected.
- **store:** atomic save survives a simulated crash mid-write; log is append-only; version
  increments.
- **server (integration, real HTTP):** concurrent claims of different tasks both land; concurrent
  claim of the same task → one wins, the other gets a clear conflict; oversize body rejected; bad
  project id rejected; nameless write rejected; `since=` returns unchanged.
- Manual: phone check on a narrow viewport before handing it to the house.

## 8. Left to the builder

- Exact visual style (follow artifact-free, plain, high-contrast; large tap targets ≥44 px).
- Polling interval tuning.
- Whether "claimed" for the self-review rule includes tasks the person claimed and later unclaimed
  (drafter's call pending check).
