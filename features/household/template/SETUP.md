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

## Calendar sync (optional)

Event notes in `Events/` sync two-way with a shared calendar through vdirsyncer. Skip this section if the household only wants the ledger. Everything marked "verify at setup" is something that changes outside this repository (package names, Google's console menus); check it on the day.

### 1. Install the tools

`sudo apt install -y vdirsyncer python3-icalendar python3-yaml python3-aiohttp-oauthlib libsecret-tools`

- `python3-icalendar` brings `dateutil` with it.
- `python3-aiohttp-oauthlib` is needed by vdirsyncer's Google storage. Verify at setup: if the package is not found, `pip install aiohttp-oauthlib` into the same Python vdirsyncer uses.
- `libsecret-tools` provides `secret-tool`, which keeps the Google secrets in the system keyring instead of in any file.

### 2. Create Google OAuth credentials (on the household Google account)

Menus change; verify at setup.

1. In the Google Cloud console, create a project and enable the Google Calendar API (and the CalDAV API if offered).
2. Configure the OAuth consent screen. While the app is in "Testing", add the household Gmail address (`<household-gmail>`) as a test user, or sign-in will be refused.
3. Create credentials of type OAuth client ID, application type "Desktop app". Note the client ID and client secret.
4. Store them in the keyring (each command prompts for the value; nothing goes into a file):

```
secret-tool store --label="household client id" service household key client_id
secret-tool store --label="household client secret" service household key client_secret
```

### 3. Configure vdirsyncer

1. Copy `vdirsyncer.conf.example` to `vdirsyncer.conf` (inside the vault is fine: it holds no secrets) and set `[storage local]` `path` to the absolute path of this vault's `Events/.ics`.
2. In `household.yaml`, set `timezone` (an IANA name such as `America/Los_Angeles`) and `vdirsyncer_config` (path to the file above).
3. The OAuth token is written to `token_file` (default `~/.local/share/household/google-token`), outside the vault. Never copy it into the vault or the repository.
4. Run `vdirsyncer -c <path to vdirsyncer.conf> discover` once, by hand. The first run opens a browser for Google's consent screen: sign in as the household account and allow access. Choose the shared house calendar when asked.
5. Verify at setup: the calendar's URL or ID, and whether the Google storage wants `collections = ["from b"]` instead of `null`. If `discover` or `sync` complains about collections, follow vdirsyncer's own message and the comments in the example file. Do not commit a real calendar ID to a public repository.

### 4. Try it by hand

```
cd <lmf>/features/household && python3 -m household calendar sync --vault <vault>
```

Add an event from a phone, sync, and look for the new note in `Events/`. Add one with `event add`, sync, and look for it on the phone.

Verify at setup that the calendar never lowers an event's `SEQUENCE` (the revision number in its `.ics`) and never moves its `LAST-MODIFIED` backwards. The sync treats a calendar copy as a stale copy, and flags a conflict instead of taking it, when its `SEQUENCE` is lower than the last synced one, or when `SEQUENCE` is the same and its `LAST-MODIFIED` is earlier than the last synced one. How Google stamps `LAST-MODIFIED` on phone edits is not verified yet. To check: change an event's time in its note and sync; note the `SEQUENCE:` and `LAST-MODIFIED:` lines in its `Events/.ics` file; then change only its title on a phone and sync again. The note should take the new title with no conflict, `SEQUENCE:` should not have gone down, and `LAST-MODIFIED:` should be later than before (or absent). If a conflict appears there, the calendar lowers `SEQUENCE` or `LAST-MODIFIED`: phone edits would come back as conflicts, so stop and report it before relying on the timer. If `LAST-MODIFIED` is missing or unchanged, report that too: the stale-copy check then rests on `SEQUENCE` alone, and a title-only phone edit restored from an old copy would not be caught.

### 5. Run it every 15 minutes (systemd user units)

```
mkdir -p ~/.config/systemd/user
cp <lmf>/features/household/systemd/household-calendar-sync.* ~/.config/systemd/user/
```

Edit `household-calendar-sync.service` and replace `<lmf>` and `<vault>` with absolute paths. The unit runs the same command as above from the feature directory (`WorkingDirectory=`). Point `<lmf>` at a dedicated LMF checkout or worktree kept on `main`, not at a checkout someone develops in: the timer runs whatever code is checked out there, every 15 minutes, against the real calendar. Then:

```
systemctl --user daemon-reload
systemctl --user enable --now household-calendar-sync.timer
systemctl --user list-timers household-calendar-sync.timer
```

`Persistent=true` makes a run missed while the machine was off happen at the next start. The unit never passes `--force`, so a refusal stops that run and waits for a person. A refused or failed run is visible in two places: a line in `Logs/household.log` (`journalctl --user -u household-calendar-sync.service` shows the same text), and a `⚠️ Last calendar sync was refused at <time>: <reason>` line in the bulletin until a later sync succeeds. If you want it to survive logging out, run `loginctl enable-linger $USER` once. The bulletin also shows `⚠️ Calendar last synced <time> (timer may be stopped)` when no networked sync has succeeded for 2 hours (or `⚠️ Calendar has never synced` on a configured vault that never synced).

After a reboot the login keyring stays locked until someone logs in to the desktop session. Until then `secret-tool` cannot hand vdirsyncer the Google secrets, so every run fails; it shows in `Logs/household.log` and in the bulletin. Logging in unlocks it; the next run catches up. `enable-linger` keeps the timer running but does not unlock the keyring.

### 6. What to do when it refuses

Refusals are protective. The short version (the full table is in `SOPs/calendar.md`):

- **Calendar files missing from `Events/.ics`:** restore the folder from a commit made after the last successful sync, e.g. `git checkout <commit> -- Events/.ics`. From an older commit, expect conflicts: ask the seat holder to resolve each one. Never delete `Events/.sync-state.json`. `--force` does not override this.
- **More than half the events vanished at once:** confirm in the calendar app; run `calendar sync --force` only if the deletions are real.
- **vdirsyncer says a storage was "completely emptied":** stop and investigate. Never use vdirsyncer's own `--force-delete`.

### Git

The vault may be committed to git, `Events/.ics` included; commit after a sync, so a restore point is never older than the calendar. `template/.gitignore` keeps three files out: `Events/.sync-state.json`, `Events/.pulled-deletions.json` and `Events/.sync.lock`. They are this machine's bookkeeping of the last sync, not data. A missing state file never overwrites anything (every event that differs becomes a conflict to resolve), but an old one restored from git would lower the floor that catches stale calendar copies, so they are never committed and never restored. Do not delete `Events/.sync-state.json` by hand either.

Restoring `Events/.ics` from git: use a commit made after the last successful sync. A copy older than that is caught where its `SEQUENCE` or `LAST-MODIFIED` shows it and comes back as conflicts; the seat holder resolves each one, usually `--keep note`. Never resolve them by deleting the state file.

### Nextcloud (or any CalDAV server) instead of Google

Only the `[storage remote]` block of `vdirsyncer.conf` changes; use the commented Nextcloud block in the example. Nothing in the household code names a provider.

### Housemates

Give each housemate `HOUSEMATES-CALENDAR.md` and the share invitation (or secret link). Treat the secret link like a password.

## SOP reader (optional)

A read-only web page where housemates search and read the SOPs in `SOPs/`. Edits to the files show on the next page refresh. It has no logins and is meant for the home network only.

Try it by hand (see "Running the CLI"):

```
python3 -m household serve --vault <vault>
```

It listens on port 7860 on all addresses (`--host` and `--port` change that). Open `http://<host>:7860` from any device on the network. It writes only one startup line to `Logs/household.log`.

To keep it running, use the systemd user unit:

```
mkdir -p ~/.config/systemd/user
cp <lmf>/features/household/systemd/household-sop-reader.service ~/.config/systemd/user/
```

Edit it and replace `<lmf>` and `<vault>` with absolute paths (`<lmf>` is a dedicated checkout kept on `main`). Then:

```
systemctl --user daemon-reload
systemctl --user enable --now household-sop-reader.service
```

It restarts itself if it fails. `loginctl enable-linger $USER` keeps it running after logout.

Optional: set `sop_reader_url` in `household.yaml` (for example `http://<host>:7860`) so each page shows a full link you can copy. Notes themselves cite SOPs by vault path (`SOPs/<name>.md#steps-3`), never by web address; see `SOPs/updating-sops.md`.

## Troubleshooting

Every command records one line in `Logs/household.log`: what ran, with which flags, and what happened (refusals and errors included). Read it first when something went wrong. It is never edited by hand. Runs stopped with Ctrl-C are not logged. For calendar problems see `SOPs/calendar.md`.

## Adding a member or a category

The journal is checked strictly (`hledger check accounts commodities`), so two edits are always needed together:

1. Add the name to `members` or `categories` in `household.yaml`.
2. Add the matching line to `Ledger/house.journal`:
   - member: `account equity:members:<member>`
   - category: `account expenses:house:<category>`

Doing only one of them makes the next write fail with an undeclared-account error.

No credentials or account numbers are stored in the repository. Accounts are named only.
