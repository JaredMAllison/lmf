# Reconciliation mismatches

Flagged, never silently corrected. Each entry says what the bank reported, what the ledger holds, and the difference.

Line format: `- [ ] YYYY-MM-DD stated $X, ledger $Y, difference $Z` (difference = stated minus ledger).
A later matching reconciliation marks open lines `- [x]` and appends `resolved YYYY-MM-DD`.
