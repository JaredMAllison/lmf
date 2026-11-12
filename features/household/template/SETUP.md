# Setup

1. Install hledger (`apt install hledger`) and Python 3.12 with PyYAML (`pip install pyyaml pytest`).
2. Clone the vault repository.
3. Clone the LMF repository; the `household` CLI lives in `<lmf>/features/household`. It is not installed as a package.
4. Set `seat_holder` in `household.yaml` to the member who now holds the Household Administrator seat.
5. In `<lmf>/features/household`, run `python3 -m pytest` to confirm the tooling works.

## Running the CLI

The skills write commands as `python -m household <command> --vault <vault> ...`. Run them either way:

- from the feature directory: `cd <lmf>/features/household && python3 -m household <command> --vault <vault> ...`
- from anywhere: `PYTHONPATH=<lmf>/features/household python3 -m household <command> --vault <vault> ...`

`<lmf>` is where the LMF repository was cloned and `<vault>` is this vault's folder. A negative balance is written with `=`, as in `--balance=-$5`, so it is not read as an option.

## Troubleshooting

Every command records one line in `Logs/household.log`: what ran, with which flags, and what happened (refusals and errors included). Read it first when something went wrong. It is never edited by hand.

## Adding a member or a category

The journal is checked strictly (`hledger check accounts commodities`), so two edits are always needed together:

1. Add the name to `members` or `categories` in `household.yaml`.
2. Add the matching line to `Ledger/house.journal`:
   - member: `account equity:members:<member>`
   - category: `account expenses:house:<category>`

Doing only one of them makes the next write fail with an undeclared-account error.

No credentials or account numbers are stored in the repository. Accounts are named only.
