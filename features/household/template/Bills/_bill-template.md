---
type: bill
title: Example bill          # becomes the ledger description; see rules below
status: queued               # queued | done | cancelled (anything else is an error)
payee: Example Utility
amount: 100.00
category: utilities          # must be one of the categories in household.yaml
recurrence: monthly          # weekly | biweekly | monthly | quarterly | yearly | once
due_day: 15                  # day of month; monthly and longer only
goal_date: 2026-01-15        # next due date
paid_from: shared            # default payer: shared, or a member name
last_paid:
---

Notes about this bill go here.

## Rules for `title`

The title is written into the ledger as the transaction description, and the transaction
carries a comment `bill:<this file's name without .md>`. Because hledger parses those
characters specially, a title must not contain `;`, `=`, `|`, or any control character
(including newlines), and must not start with a date, `*`, `!` or `(` (hledger reads those
as a date, a status mark or a code). `Reconciled with bank` is reserved for reconciliation
entries. The CLI rejects such titles before writing anything.
