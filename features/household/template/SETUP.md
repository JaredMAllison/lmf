# Setup

1. Install hledger (`apt install hledger`) and Python 3.12 with PyYAML (`pip install pyyaml pytest`).
2. Clone the vault repository.
3. Set `seat_holder` in `household.yaml` to the member who now holds the Household Administrator seat.
4. In the household feature directory, run `python3 -m pytest` to confirm the tooling works.

## Adding a member or a category

The journal is checked strictly (`hledger check accounts commodities`), so two edits are always needed together:

1. Add the name to `members` or `categories` in `household.yaml`.
2. Add the matching line to `Ledger/house.journal`:
   - member: `account equity:members:<member>`
   - category: `account expenses:house:<category>`

Doing only one of them makes the next write fail with an undeclared-account error.

No credentials or account numbers are stored in the repository. Accounts are named only.
