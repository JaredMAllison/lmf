# Floor setup script — design

**Date:** 2026-12-03
**Status:** approved 2026-12-03; built on feature/floor-setup
**Author:** Claude von Marlin (drafted) · operator (decisions marked *(operator)*)
**Feature:** `features/floor_setup/`

---

## Why

The reference instance's decision record marlin-adr-078 makes **git the source of truth**, moves the **floor services** (capture, surfacing, dashboard) to a dedicated, reliably powered **service host**, and keeps the laptop as the **authoring clone and standby**. Its §5: *the service host is built by script, never by hand.* The script is the documentation, and moving to new hardware means running it on the new machine ("cattle, not a pet").

lmf-adr-021 (Instance Portability, accepted) requires every instance to have a recovery artifact that includes a **bootstrap script**. This is that script for the floor.

The first target is a Steam Deck on SteamOS 3: immutable root, no root by default, rootless Podman, Python 3.14 with `tomllib` and `yaml`, plus `openssl` and `curl`. The script must not depend on that hardware, but it must work within those limits.

**Seed:** the instance's private machine-config repo already holds the services' compose file, nginx configs, systemd units, backup scripts, and a rebuild order written for doing it by hand. This feature turns that order into code. The instance-specific values move into a config file in that private repo.

## Goals

1. Take a bare machine that has Python ≥ 3.11, git, Podman with compose, and systemd user services, and **install a complete floor** that is ready to take over.
2. **Install everything; start only what is safe to run beside the current host.** Services that write to the vault are installed but stay stopped until cutover (see Single writer).
3. **Re-runnable.** A second run with nothing changed changes nothing and says so. A run after the config changes applies only the difference.
4. **No personal data in LMF.** Every instance value comes from a config file kept in the instance's private repo. **Secrets come from neither:** they are files the operator puts in place.
5. **Rootless.** Nothing needs root, so it runs on SteamOS, and a system update cannot undo it.
6. A plain report at the end: what is installed, what is running, what is stopped and why, and what is missing.

## Non-goals (this version)

- **Cutover itself** (ADR-078 step 7). The script provides `start-writers` and `stop-writers`; the decision to use them belongs to the operator.
- **Push credentials for service-write commits** (ADR-078 step 6). `start-writers` refuses until they exist (see decision 3).
- **Knowledge Loom** on the service host. Wanted later, on both nodes *(operator)*. Blocked on: Loom has no working HTTP mode, and the host lacks OpenBLAS without root. The design leaves room for a `loom` service entry.
- **Ariel** (orchestrator). The model already runs on the target host. The orchestrator is added when it has a working runtime. The scope choice was made partly to push this *(operator: "It pushes me to enable Ariel as a daily driver")*.
- **Spellbook (ttyd), opencode, Claude Code.** These are authoring tools and stay on the authoring clone *(operator, scope option A)*. A multi-session Spellbook that reaches sessions on several hosts is seeded separately.
- **Phone and bookmark addresses.** Pointing devices at the new host belongs to cutover.

## Anti-goals (would be a failure even if it "works")

- **Two writers at once.** If the script ever starts the surfacing engine, webhook, SMS gateway, or email intake while another host runs them, the single-writer rule (marlin-adr-042) is broken. Git keeps the cost to a merge, not corruption, but it is still a failure of this script.
- A secret in a repo, in a git remote URL, in a log, or in command-line arguments where `ps` shows it.
- A run that needs a person at the keyboard partway through. Any prompt happens before changes start, or not at all.
- Personal values hard-coded in LMF.

## Constraints found (witnessed 2026-12-03)

| Constraint | Consequence |
|---|---|
| No root without the operator present | Rootless only. TLS on high ports (e.g. 9443), not 443 *(assistant call; operator has root but would need to be at the device)* |
| `ip_unprivileged_port_start = 1024` | Same as above |
| Rootless Podman, not Docker | Compose templates use `host.containers.internal`, not `host.docker.internal` |
| No `gh`, no `restic` | Restic is fetched as a pinned release binary and its SHA-256 checked. Repos are cloned over HTTPS with a token file (below) |
| Vault, service code, and config repos are **private**; cockpit, TTF, and LMF are public | A read credential is needed to clone |
| Memory: 14 GiB total. The floor measured ~0.8 GiB on the current host (voice upload 549 MiB, the rest 10–75 MiB each). Most current use is browser processes, not the model | Preflight reports free memory and warns below a threshold. It does not refuse |
| Linger is on; sleep and suspend are masked (done earlier, by hand) | Preflight checks both and warns if they are not set |

## Approaches considered

| Approach | Trade-off | Verdict |
|---|---|---|
| **A. One Python script, stdlib only, run on the target, reading the instance's TOML config; templates in LMF** | Testable, re-runnable, no new dependencies. Matches "run the script on the new machine" | **Chosen** *(operator)* |
| B. Ansible playbook run from the authoring clone | Standard tool and idempotent, but adds a dependency and needs a second machine to build the first. Breaks portability | Rejected |
| C. Bash script | Fewest parts, but hard to make re-runnable, hard to test, poor at config | Rejected |

## Design

### Layout

```
features/floor_setup/
  floor_setup.py          # CLI entry; stdlib only
  README.md
  templates/
    systemd/              # unit templates with {placeholders}
    compose/              # podman compose template
    nginx/                # TLS + basic-auth front, one server block per operator
  tests/
```

### Commands

| Command | Does |
|---|---|
| `plan` | Preflight, then lists every change `apply` would make. Changes nothing. The default when run without a command |
| `apply` | Makes the changes. Starts **standby-safe** services only |
| `start-writers` / `stop-writers` | Cutover controls. `start-writers` refuses unless given `--i-am-the-host`. A check of the other host is out of scope (see Open) |
| `check` | Health report: unit states, ports answering, last backup time, writer state |

All commands take `--config <path to instance TOML>`.

### Instance config (TOML, in the private repo)

The config holds every instance value and no secret: repos (URL, path, branch); operators (name and cockpit port each); services, each marked **`writer`** or **`standby`**; host values (hostname or IP for the TLS certificate, ports); backup (target, schedule, paths). Secrets are listed as a **manifest** of expected file paths, for example `~/.config/lmf/secrets/htpasswd-<operator>`, the voice upload token, and the git read token. The script checks that each file exists and has mode 600. It never reads a secret into its own output.

*Builder's call:* exact schema and key names. Keep it flat and commented, because the operator edits it under stress.

### Single writer (the safety rule)

Each service is classed in the config:

- **writer**: writes to the vault, or acts as the system of record (surfacing engine timer, webhook, SMS gateway, gv-keygen, email intake). `apply` writes the unit files but **does not start them or enable them at boot.** Only `start-writers` does (decision 3).
- **standby**: safe beside another host (nginx front, cockpit containers, TTF, voice upload, the backup timer, `clone_follow`-style pulls). `apply` starts these.

**Voice upload is standby, with a caveat.** It receives recordings from phones, and the archive is not in git. Once phones point at the new host, it holds the newest recordings. That is why the host backs up to the authoring clone nightly (below). Phones are only re-pointed at cutover.

### Repos and credentials

Clones go over HTTPS. A read-only token is supplied as a file, and git reads it through a credential helper (`GIT_ASKPASS` or a helper script) from that file. **The token never goes into a remote URL or `.git/config`.** Branch is per repo in config. An existing clone is fetched and checked for a clean tree. It is never reset or overwritten; a dirty clone is reported and skipped.

### Containers

One compose project, rendered from the template: one cockpit container plus one nginx front per operator, the voice upload service, and TTF. Rootless Podman with `restart: unless-stopped`; `podman-restart.service` brings them back at boot, behind a drop-in that waits for a default route (a user instance's `network-online.target` does not wait for the system network; added 2026-12-05). Images are built from **committed refs** of their repos, never a dirty tree (marlin-adr-055).

### TLS

On first run the script generates a **local CA** and a server certificate for the configured host name and IP (via `openssl`). Both are kept under `~/.config/lmf/tls/`; the CA key is mode 600. The CA certificate is exported so phones and laptops can trust it once. Later runs reuse the CA and re-issue the server certificate only when the name, IP, or expiry requires it. nginx serves TLS on high ports with basic auth per operator, as the current cockpit front does.

### Backup, host → authoring clone *(operator, option A)*

A nightly restic run from the service host to the authoring clone, mirroring today's run in the other direction. It covers the vault folder, the voice archive, images, and `~/.config/lmf/` (TLS, not secrets; see Open). Restic: a pinned release binary with SHA-256 checked, into `~/.local/bin`. The repo password comes from a secret file. The **receiving side** needs a restricted key entry (sftp-only, as the existing interim backup does). The script **prints** that line for the operator to install there. It does not reach into the other machine.

### Preflight (every command)

Python ≥ 3.11 · git · podman + compose provider · systemd user session + linger · free disk and memory (warn below thresholds) · sleep/suspend masked (warn) · the secrets manifest (missing → the services that need it are reported and skipped, never started without it) · ports free.

### Output

Every command ends with one table: each piece, its state, and why. The vocabulary: `installed`, `running`, `stopped (writer: host is elsewhere)`, `skipped (missing secret X)`, `unchanged`, `failed (reason)`.

## Testing

- Config parsing, template rendering, and the plan's diff (what would change) are tested against temp directories with real files.
- Commands that touch the system (`systemctl --user`, `podman`, `git`) go through **one runner**. Tests record its calls to check *what would be run* (for example, that `apply` never starts a writer). The real behaviour is proven on the target in ADR-078 step 4: a run, a second run that reports no changes, then a reboot.
- Required cases: re-running is a no-op; a writer is never started by `apply`; a missing secret skips its service; a dirty clone is not touched; the token never appears in `.git/config`, a URL, or output.

## Decisions from the builder check

A reviewer read this doc as its builder. These answers come from existing doctrine or are the drafter's calls. Each is marked.

1. **LMF knows no service set; the config defines it** *(doctrine: LMF build rule, no instance-specific code)*. LMF ships **generic** templates only: a "python service" unit, a "timer" unit, a compose service block, an nginx server block. Each service in the instance TOML declares its name, class (`writer`/`standby`), kind (`unit`/`timer`/`container`), repo, working directory, command, schedule, port, environment, and the secret files it needs. Marlin's actual service list lives only in the private config. The private seed repo is a **reference** for writing that config. Its files are not copied into LMF.
2. **Native services run from a per-repo virtualenv** *(drafter's call)*. Witnessed: the target has `yaml` but not `requests`, which the service code requires. `apply` creates `~/.local/share/lmf/venvs/<repo>` and installs that repo's `requirements.txt` with user-space pip. No root, and nothing touches the system Python. The builder may pin versions. **Containers** are built on the target from the cloned committed ref (marlin-adr-055), never pulled from a registry. **Compose provider:** `docker-compose` against the Podman socket (witnessed installed and working on the target, 2026-11-27).
3. **Writer state** *(drafter's call)*. A state file, `~/.config/lmf/floor-state.toml`, records `role = "standby" | "host"` and the time it changed. `start-writers` sets `host` and **enables** the writer units, so they survive a reboot. `stop-writers` sets `standby` and disables them. `apply` reads the role and **never changes writer state in either direction**. `check` reports the role and flags any mismatch with unit state as a fault. **The vault clone on a standby** fast-forwards `main` (clean tree, `--ff-only`). **`start-writers` refuses unless commit-writes and a push path are configured** (ADR-078 step 6, marlin-adr-079), because a host with uncommitted service writes cannot pull. That replaces the earlier line that writers would run with commit-writes unset: they never run on this host before step 6.
4. **Backup key and the away laptop** *(drafter's call)*. The script generates a dedicated passphrase-less key for the backup only (`~/.ssh/lmf-backup`, the same pattern as the existing interim backup and tunnel keys), adds an ssh alias that disables the agent, and prints the `restrict` line for the receiving side. The receiving side is a laptop and is sometimes away, so the timer is `Persistent=true` and a missed night retries at the next run. `check` warns when the last success is over **48 h** old. That gap is accepted: while the laptop is away, the newest voice recordings exist only on the host.
5. **Secrets reach services as files, never as arguments** *(drafter's call, matches today)*. Witnessed: today's services already load credentials from files they read themselves. The SMS gateway and email intake read a config file holding the mail app password; the key generator writes per-user key files. The manifest lists every such path per service, and `apply` checks each exists with mode 600. Where a service needs a secret in its environment, the unit uses `EnvironmentFile=` pointing at a mode-600 file. Never `Environment=`, and never the command line. Today's units carry a desktop-session `DISPLAY`/`DBUS` for one desktop notification. On the host that notification is a no-op (logged), and the variables are dropped.

## Left to the builder

Schema details; module split inside the feature; warning thresholds; the restic version pinned; cert lifetimes; how `check` tests each port; dependency pinning for the venvs.

## Open (not blocking this version)

- **Which TTF.** The current host runs three TTF instances (a user unit, and two containers on different ports). The config names the one to run. Picking it is the operator's call at config time.
- Whether `start-writers` should check that the other host's writers are stopped (for example over ssh) or trust the operator. 042 says the human is the consensus; v1 trusts the flag.
- Whether the backup includes the TLS CA key (it would put a private key into the backup set; restic encrypts it).
- How the deck reaches the private repos long-term (shared with ADR-078 step 6, push credentials).
