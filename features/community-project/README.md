# community-project

A phone-first shared board for one household project with a deadline: a
deep clean before a visit, an inspection, a move. Anyone in the house opens
the page, picks their name, and can see straight away what's still unclaimed.

Design: `docs/superpowers/specs/2026-11-17-community-project-design.md`.

## What's on the board

Tasks move through Kanban columns: **To Do → In Progress → Done**. (The data model still stores `status: open` plus `claimed_by`; In Progress is an open task someone has started.)

| Tile | What it's for |
|---|---|
| **To Do** | Tasks nobody has started, oldest first, with one-tap **Start** (moves it to In Progress). Also lists *your* In Progress. |
| **Areas & reviews** | Each area's progress and pass state. Reviews open once every task in the area is done. Anyone who claimed or finished a task in an area can't review it. One passing review passes the area; a later fail un-passes it; new or reopened work clears earlier reviews. |
| **Tasks** | Everything, grouped by area: claim, let go, done, edit, move, archive. |
| **Open questions** | Ask, answer, resolve. |
| **Supplies needed** | Add, mark "got it". |
| **Day-of logistics** | Free notes for the day itself. |

The **Log** button shows every change: who, what, which tile, when, with
before/after on tap. Nothing is ever deleted; "Archive" hides an item and
"Show archived" brings it back.

**Names are an honor system.** Anyone can pick any name. The log is the
safeguard, not a password. Run it only on a trusted network.

## Run

Python 3.12, standard library only.

```bash
cd features/community-project
python3 -m community_project new   --data /path/to/data --seed my-seed.json
python3 -m community_project serve --data /path/to/data --port 7850
```

Open `http://<host>:7850/`. It redirects to the project with the nearest
upcoming deadline; each project also lives at `/p/<id>`.

Keep the data directory **outside** any public repo: it holds real names and
the change log.

## Seed format

See `examples/seed.example.json`.

```json
{
  "id": "spring-clean",                  // a-z, 0-9, '-' ; becomes the URL
  "title": "Spring clean",
  "deadline": "2026-01-03T09:00",        // local time
  "roster": ["alice", "bob", "carol"],   // name buttons on the picker
  "areas": [{"name": "Kitchen", "tasks": ["Wipe counters", "Mop floor"]}],
  "tasks": ["A task with no area"],
  "supplies": ["Trash bags"],
  "questions": ["Who lets the visitor in?"],
  "notes": ["Pets go in the back room"]
}
```

## systemd (user) example

```ini
# ~/.config/systemd/user/community-project.service
[Unit]
Description=Community Project board

[Service]
WorkingDirectory=/path/to/lmf/features/community-project
ExecStart=/usr/bin/python3 -m community_project serve --data /path/to/data --port 7850
Restart=on-failure

[Install]
WantedBy=default.target
```

`systemctl --user daemon-reload && systemctl --user enable --now community-project`

## Files

- `model.py`: board shape, operations, review rule (no I/O)
- `store.py`: atomic JSON save and append-only JSONL log (I/O only)
- `server.py`: HTTP routing, limits, one lock around every write
- `static/`: the page (vanilla JS, no build step; all text via `textContent`)

## Tests

```bash
cd features/community-project && python3 -m pytest -q
```
