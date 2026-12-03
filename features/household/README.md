# household

A generic LMF feature: a plain-text household ledger for a shared *extension* vault. Recurring bill notes, an hledger journal, bank reconciliation, a house bulletin and an expense forecast, all driven by one CLI.

## Install

Python 3.12, PyYAML 6, pytest and hledger (`apt install hledger`). Calendar sync also needs `vdirsyncer`, `python3-icalendar` and, for Google, `python3-aiohttp-oauthlib` (see the template's `SETUP.md`).

## Use

The CLI is not installed as a package. Run it from this directory, or from anywhere with `PYTHONPATH=<lmf>/features/household python3 -m household ...`:

```
python -m household init --vault /path/to/new-vault
```

`init` copies `template/` (grounding `VAULT.md` with the Household Administrator role archetype, SOPs, skills, example `household.yaml`) into an empty directory. Edit `household.yaml` for your members.

Every command takes `--vault <path>` (default: current directory). Dates are `YYYY-MM-DD` and default to today.

| Command | What it does |
|---|---|
| `init` | copy the template into an empty directory |
| `open --date D --balance A` | record the opening balance (may be 0 or negative); runs once |
| `contribute --member M --amount A [--date D]` | record money a member put into the shared account |
| `pay BILL [--from shared\|MEMBER] [--amount A] [--date D] [--again]` | record a bill payment and advance the bill (`--again`: extra charge, no advance) |
| `reconcile --balance A [--date D]` | compare the bank balance with the ledger |
| `bulletin [--days 14] [--date D] [--posted]` | print the house bulletin |
| `forecast [--months 3] [--date D]` | expense-only outlook; writes nothing |
| `event add --title T --start S [--end E] [--location L] [--description D] [--rrule R]` | create an event note (`S` is `YYYY-MM-DD` for all day, or `YYYY-MM-DD HH:MM`) |
| `calendar sync [--no-network] [--force]` | pull from the calendar via vdirsyncer, merge with the notes, push back |
| `calendar resolve EVENT --keep note\|calendar` | settle an event that changed on both sides |
| `serve [--host H] [--port P]` | read-only SOP web page (default `0.0.0.0:7860`); keeps running |

Behaviours worth knowing:

- `pay` refuses a payment that is a cycle ahead (`paid_on` on or before the previous due date), one that comes within 3 days (weekly) or 7 days (all other recurrences) of `last_paid`, or one for a bill that is `done`; `--again` overrides. `pay --again` records an extra charge, not a new cycle: it writes the journal entry and sets `last_paid` but does not advance `goal_date`. A `cancelled` bill is an error. A shared-account payment dated before the last reconciliation is refused by the ledger check; report it to the operator and do not change the journal.
- `open` and `reconcile` accept a balance of 0 or a negative one (`-5`, `-$5`, `$-5`); pass a negative as `--balance=-5` so it is not read as an option.
- `reconcile` exits 0 on a match and on a mismatch. A mismatch is appended to `Ledger/mismatches.md` and never corrects the journal; a later match resolves the open mismatches dated on or before it.
- `bulletin` only prints. `bulletin --posted` also records `YYYY-MM-DD <txnidx>` in `Ledger/bulletins.log` (the date and the journal's highest transaction index) and refuses a date earlier than the last one posted. "Covered" is every expense not reported before: a higher index catches a payment recorded late with an earlier date. Old date-only log lines still work, with the date filter. It lists bills due within `--days` (past-due ones included) by date, and "Covered since last bulletin" with each payment's payer. It never prints per-member shortfall lines.
- `forecast` covers expenses only: the current month plus `--months` following months. One line per month, then Total.
- Bill titles become ledger descriptions. Titles must not contain `;`, `=`, `|` or control characters, must not start with a date, `*`, `!` or `(`, and must not be `Reconciled with bank`. A bill `status` must be `queued`, `done` or `cancelled`.

## Run log

Every command appends exactly one JSON line to `<vault>/Logs/household.log` (created on first use): `ts`, `run_id`, `command`, `args`, `status` (`ok`, `refused`, `error`), `exit_code`, `message` and a command-specific `outcome` (amounts, bill stem, reconcile figures, sync report with uids, and on a vdirsyncer failure the `phase`, exit code and last 2000 characters of its stderr). It is append-only and never rewritten. The bulletin text and credentials are never logged. Long values are clipped (args at 200 characters, messages and stderr at their last 2000). Ctrl-C (KeyboardInterrupt) is not logged. If the log cannot be written, the command prints a one-line warning on stderr and keeps its own exit code. Use it to answer "what ran, and what happened" when something went wrong; `grep '"status": "refused"' Logs/household.log` finds refusals.

## Calendar

Event notes in `Events/` are the source of truth; vdirsyncer mirrors `Events/.ics/` to a shared calendar (Google now, Nextcloud or any CalDAV later, by changing only `vdirsyncer.conf`). Phone edits flow back into the notes with no approval step. Setup, the systemd timer (`systemd/`), and housemate instructions are in `template/SETUP.md` and `template/HOUSEMATES-CALENDAR.md`; the procedure is `template/SOPs/calendar.md`.

- **Refusals are protective.** Missing calendar files in `Events/.ics` stop the sync in every mode and `--force` never overrides it: restore the folder from a commit made after the last successful sync (an older one yields conflicts for the seat holder to resolve; never delete `Events/.sync-state.json`, which `template/.gitignore` keeps out of git along with the other sync bookkeeping). If more than half the known events (and more than 3) vanish from the calendar at once, the sync stops; confirm in the calendar app, then `calendar sync --force` only if the deletions are real. Never use vdirsyncer's own `--force-delete`. The timer never passes `--force`.
- **A failed push** leaves the notes updated; the next sync retries, and phone edits made meanwhile come back as conflicts, not overwrites.
- **Changes during the push:** the push is a full two-way sync. An event a phone changes or deletes while it runs is reported as "changed on the calendar during the push", its sync state is left as it was before the run, and the next sync settles it (a conflict if the note changed too). A calendar copy whose `SEQUENCE` is below the last synced one (a git restore, an old backup), or ties it with an earlier `LAST-MODIFIED` (when both copies carry one), is flagged as a conflict, never adopted; with `LAST-MODIFIED` missing on either side only `SEQUENCE` is compared.
- **One run at a time:** `calendar sync` and `calendar resolve` take a lock on `Events/.sync.lock`; a second run stops with "another calendar sync is running".
- **Conflicts** (changed on both sides) are flagged in the bulletin; `calendar resolve EVENT --keep note|calendar` settles one. An assistant shows both versions and never picks.
- **Deletions:** deleting an event on a phone marks the note `cancelled` and the calendar shows it cancelled; deleting an already-cancelled event on a phone is final. Nothing is ever deleted from the vault.
- **Limits:** changing the time of a repeating event from the note side does not move one-off changes made on phones; the bulletin follows the note, so a phone's skipped dates (EXDATE) can still be listed; an all-day `end` is exclusive.
- The bulletin adds `⚠️ Last calendar sync was refused at <time>: <reason>` (or `failed at <time> (<step>, vdirsyncer exit <code>): <error>`) from the run log until a later networked sync succeeds (`--no-network` runs neither show nor clear it), and `⚠️ Calendar last synced <time> (timer may be stopped)` when no networked sync has succeeded for 2 hours.
- The money commands do not need `python3-icalendar` or `dateutil`; only the event and calendar commands (and the bulletin on a vault with a `timezone`) import them.

## SOPs and the reader

Each SOP in `template/SOPs/` is a markdown file with frontmatter `title`, `domain` (free text; a missing one is listed under Other), `updated`, and optional `status` (`retired` hides it by default). The body opens with `## For everyone` (2 to 4 plain steps a housemate can follow), then Purpose, Trigger, Steps, Files touched and Command for the seat holder. `serve` shows them grouped by domain with search, read-only and with no logins; an SOP's address is its file name, so files are never renamed. `SOPs/updating-sops.md` is the procedure for changing them; `template/SETUP.md` ("SOP reader") covers running it and the systemd unit (`systemd/household-sop-reader.service`).

## Adding a member or a category

The journal is checked strictly (`hledger check accounts commodities`). Add the name to `household.yaml` **and** add a matching `account` line to `Ledger/house.journal` (`account equity:members:<member>` or `account expenses:house:<category>`). Either edit alone makes writes fail.

Each command has a plain-language skill in `template/Skills/`, and `template/SOPs/house-finances.md` maps commands to skills.

## Test

```
python3 -m pytest -v
```
