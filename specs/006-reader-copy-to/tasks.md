# Tasks: Reader "Copy to"

Code tasks run in the cockpit worktree `~/git/cockpit/.worktrees/reader-copy-to` (branch `feat/reader-copy-to`). Each is independently testable; each ends with its tests green and a commit.

- [ ] **T1 · Pure server helpers.** `holotable/reader_copy.py`: `strip_frontmatter`, `outbox_note`, `inbox_text`, `append_to_open`. Tests in `tests/test_reader_copy.py`, including map byte-preservation and the no-`## Open` refusal. (FR-005, FR-006, FR-007)
- [ ] **T2 · Dispatcher with guards and writes.** `copy()` in the same module: path guards, fresh source read, map status re-check through `session_maps`, atomic writes, Outbox collision suffix, Inbox through `append_capture`. Tests on a tmp vault. (FR-004–FR-008)
- [ ] **T3 · Route.** `POST /api/reader/copy` in `cockpit.py` with a size cap; `tests/test_reader_copy_route.py` following `test_append_inbox_route.py`. (FR-003, FR-008)
- [ ] **T4 · Client helpers.** `holotable-ui/copy.js`: frontmatter strip (parity with Python), selection-inside-element; `tests-js/copy.test.js`. (FR-002)
- [ ] **T5 · Reader UI.** COPY TO chip and menu in `ReaderView`; Clipboard path; inline panel for Outbox/Inbox/Map with map picker; result line. Note pages only. (FR-001, FR-002, FR-008)
- [ ] **T6 · Docs.** Amend the 2026-12-11 session-map Reader design (decision 8); README; CHANGELOG.
- [ ] **T7 · Final review and manual check.** Whole-branch review; run every destination from the holotable on a test build; then PR.
