# household

A generic LMF feature: a plain-text household ledger for a shared *extension* vault. Recurring bill notes, an hledger journal, bank reconciliation, a house bulletin and an expense forecast, all driven by one CLI.

## Install

Python 3.12, PyYAML 6, pytest and hledger (`apt install hledger`).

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

Behaviours worth knowing:

- `pay` refuses a payment that is a cycle ahead (`paid_on` on or before the previous due date), one that comes within 3 days (weekly) or 7 days (all other recurrences) of `last_paid`, or one for a bill that is `done`; `--again` overrides. `pay --again` records an extra charge, not a new cycle: it writes the journal entry and sets `last_paid` but does not advance `goal_date`. A `cancelled` bill is an error. A shared-account payment dated before the last reconciliation is refused by the ledger check; report it to the operator and do not change the journal.
- `open` and `reconcile` accept a balance of 0 or a negative one (`-5`, `-$5`, `$-5`); pass a negative as `--balance=-5` so it is not read as an option.
- `reconcile` exits 0 on a match and on a mismatch. A mismatch is appended to `Ledger/mismatches.md` and never corrects the journal; a later match resolves the open mismatches dated on or before it.
- `bulletin` only prints. `bulletin --posted` also records `YYYY-MM-DD <txnidx>` in `Ledger/bulletins.log` (the date and the journal's highest transaction index) and refuses a date earlier than the last one posted. "Covered" is every expense not reported before: a higher index catches a payment recorded late with an earlier date. Old date-only log lines still work, with the date filter. It lists bills due within `--days` (past-due ones included) by date, and "Covered since last bulletin" with each payment's payer. It never prints per-member shortfall lines.
- `forecast` covers expenses only: the current month plus `--months` following months. One line per month, then Total.
- Bill titles become ledger descriptions. Titles must not contain `;`, `=`, `|` or control characters, must not start with a date, `*`, `!` or `(`, and must not be `Reconciled with bank`. A bill `status` must be `queued`, `done` or `cancelled`.

## Run log

Every command appends exactly one JSON line to `<vault>/Logs/household.log` (created on first use): `ts`, `run_id`, `command`, `args`, `status` (`ok`, `refused`, `error`), `exit_code`, `message` and a command-specific `outcome` (amounts, bill stem, reconcile figures, sync report with uids, and on a vdirsyncer failure the `phase`, exit code and last 2000 characters of its stderr). It is append-only and never rewritten. The bulletin text and credentials are never logged. Long values are clipped (args at 200 characters, messages and stderr at their last 2000). Ctrl-C (KeyboardInterrupt) is not logged. If the log cannot be written, the command prints a one-line warning on stderr and keeps its own exit code. Use it to answer "what ran, and what happened" when something went wrong; `grep '"status": "refused"' Logs/household.log` finds refusals.

## Adding a member or a category

The journal is checked strictly (`hledger check accounts commodities`). Add the name to `household.yaml` **and** add a matching `account` line to `Ledger/house.journal` (`account equity:members:<member>` or `account expenses:house:<category>`). Either edit alone makes writes fail.

Each command has a plain-language skill in `template/Skills/`, and `template/SOPs/house-finances.md` maps commands to skills.

## Test

```
python3 -m pytest -v
```
