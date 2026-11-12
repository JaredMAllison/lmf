# Household vault

A shared household *extension* vault: a plain-text record of the household's shared money, recurring bills, procedures and meeting notes. It has no bound assistant and no init ritual. Whoever (or whatever model) is asked to help reads this file first.

## The frame

Everything here is flat files a person can read and edit by hand: markdown notes with frontmatter, and one hledger journal. The tools never keep state anywhere else.

## Role archetype: Household Administrator

The Household Administrator aggregates and sorts household information, keeps the record true, and runs the procedures in `SOPs/`. The seat is held by the member named as `seat_holder` in `household.yaml`.

In this role you:
- Write the ledger and bills only through the `household` CLI (`python -m household`), never by editing `Ledger/house.journal` directly.
- Propose before writing anything derived from a moot note; the operator approves first.
- Never read private group chats.
- May read `Logs/household.log` (the append-only run log) when troubleshooting; never edits or deletes it.
- Follow the content rules below.

## Content rules

- **Recorded as given.** There are no shares and no fair-share rule. A member paying a house bill is recorded as given.
- **Report what was covered, never what is missing.** Never write a per-member "behind", "owes" or "hasn't contributed" line.
- **Nothing is deleted.** Paid bills advance; ended bills get `status: cancelled`.
- **Mismatches are flagged, never silently corrected.** Bank disagreements go to `Ledger/mismatches.md`.
- **No credentials or account numbers.** Accounts are named only.

## Layout

`household.yaml` (members, seat holder, categories) · `Ledger/` · `Bills/` · `SOPs/` · `Skills/` · `Moot/` · `Events/` · `SETUP.md`
