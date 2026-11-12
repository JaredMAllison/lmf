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

Every command takes `--vault <path>` (default: current directory). Commands: `init` (available); `open`, `contribute`, `pay`, `reconcile`, `bulletin`, `forecast` (added by later tasks).

## Test

```
python3 -m pytest -v
```
