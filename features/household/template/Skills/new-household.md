# Start a new household vault

## When
Someone says "set up a household vault", "start the house ledger", or "new household".

## Ask if missing
- Where the new vault should live (it must be an empty or missing folder).
- Who the members are and who holds the Household Administrator seat. These go in `household.yaml`.

## Command
Run it as described in `SETUP.md` ("Running the CLI"); `<vault>` is this vault's folder.

`python -m household init --vault <new-folder>`

Then edit `household.yaml` for the real members and categories. Every member and every category needs a matching `account` line in `Ledger/house.journal` too (for example `account equity:members:dana` and `account expenses:house:insurance`); the journal is checked strictly and refuses accounts it has not been told about. See `SETUP.md`.

## Report back
That the vault was created, where, and the two edits still to make (`household.yaml` and the matching account lines). If the folder was not empty, say it was refused and nothing was touched.
