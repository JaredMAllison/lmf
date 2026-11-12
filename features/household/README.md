# household

A generic LMF feature: a plain-text household ledger for a shared *extension* vault. Recurring bill notes, an hledger journal, bank reconciliation, a house bulletin and an expense forecast, all driven by one CLI.

## Install

Python 3.12, PyYAML 6, pytest and hledger (`apt install hledger`).

## Use

Run from this directory:

```
python -m household init --vault /path/to/new-vault
```

`init` copies `template/` (grounding `VAULT.md` with the Household Administrator role archetype, SOPs, skills, example `household.yaml`) into an empty directory. Edit `household.yaml` for your members.

Every command takes `--vault <path>` (default: current directory). Dates are `YYYY-MM-DD` and default to today.

| Command | What it does |
|---|---|
| `init` | copy the template into an empty directory |
| `open --date D --balance A` | record the opening balance; runs once |
| `contribute --member M --amount A [--date D]` | record money a member put into the shared account |
| `pay BILL [--from shared\|MEMBER] [--amount A] [--date D] [--again]` | record a bill payment and advance the bill |
| `reconcile --balance A [--date D]` | compare the bank balance with the ledger |
| `bulletin [--days 14] [--date D] [--posted]` | print the house bulletin |
| `forecast [--months 3] [--date D]` | expense-only outlook; writes nothing |

Behaviours worth knowing:

- `pay` refuses a payment that is a cycle ahead (`paid_on` on or before the previous due date) or for a bill that is `done`; `--again` overrides. A `cancelled` bill is an error.
- `reconcile` exits 0 on a match and on a mismatch. A mismatch is appended to `Ledger/mismatches.md` and never corrects the journal; a later match resolves open mismatches.
- `bulletin` only prints. `bulletin --posted` also records the date in `Ledger/bulletins.log` and refuses a date earlier than the last one posted. It lists bills due within `--days` (past-due ones included) by date, and "Covered since last bulletin" with each payment's payer. It never prints per-member shortfall lines.
- `forecast` covers expenses only: the current month plus `--months` following months. One line per month, then Total.
- Bill titles become ledger descriptions and must not contain `;`, `=`, `|` or control characters.

## Adding a member or a category

The journal is checked strictly (`hledger check accounts commodities`). Add the name to `household.yaml` **and** add a matching `account` line to `Ledger/house.journal` (`account equity:members:<member>` or `account expenses:house:<category>`). Either edit alone makes writes fail.

Each command has a plain-language skill in `template/Skills/`, and `template/SOPs/house-finances.md` maps commands to skills.

## Test

```
python3 -m pytest -v
```
