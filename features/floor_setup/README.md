# floor_setup

A stdlib-only, rootless script that installs an LMF floor on a bare machine
from one TOML instance config. It clones repos, makes virtualenvs, issues a
private TLS CA and server cert, writes systemd user units, builds and runs
the standby containers, and installs the host-to-standby backup. Writers
(the one-host-at-a-time services) are never started by `apply`; only
`start-writers` starts them, at cutover.

## Commands

Run from the LMF repo root. `--config <path>` is required on every command.

```
python3 -m features.floor_setup.floor_setup [plan] --config floor.toml
python3 -m features.floor_setup.floor_setup apply  --config floor.toml
python3 -m features.floor_setup.floor_setup check  --config floor.toml
python3 -m features.floor_setup.floor_setup start-writers --i-am-the-host --config floor.toml
python3 -m features.floor_setup.floor_setup stop-writers  --config floor.toml
```

| Command | What it does |
|---|---|
| `plan` (default) | Prints what `apply` would change. Changes nothing. |
| `apply` | Installs everything in order: preflight, repos, venvs, TLS, units, containers, backup. Safe to re-run; a finished piece reports `unchanged`. A piece that failed or was blocked is skipped along with the services that depend on it, and is retried next run. |
| `check` | Read-only health report: preflight, units, containers, listening ports, backup freshness, role. Writes nothing. |
| `start-writers` | Starts the writers and records role `host`. Needs `--i-am-the-host` and `[commit]` `writes_committed` and `push_path_configured` both true. |
| `stop-writers` | Stops the writers and records role `standby`. |

Exit codes: `0` all ok (warnings allowed), `1` any `failed (...)` row,
`2` config error or a missing tool (git, python, podman, ...).

Report states: `installed`, `running`, `unchanged`,
`stopped (writer: host is elsewhere)`, `would change: <what>`,
`skipped (<reason>)`, `warning (<reason>)`, `failed (<reason>)`. `check`
prints `running`, `installed`, `stopped (writer: host is elsewhere)`,
`skipped`, `warning` and `failed` rows (never `unchanged` or `would change`).

No secret content is ever printed; only secret names and file modes.

## Config reference

The reference is [`example.toml`](example.toml): every key is there with a
placeholder value and a comment saying what it is. Copy it and edit. It is
not duplicated here so the two cannot drift. Unknown keys are rejected.

## Rebuild under stress

1. Get the instance's config from its private repo (not `example.toml`, which is only a reference). Clone LMF, check out the config, and run `loginctl enable-linger $USER` once.
2. Put every secret file the config names in place with mode 600, from wherever you keep them. The script never creates or chmods them.
3. Run `plan`. On a bare machine some rows read `skipped (blocked: ... repo not cloned)`; they clear once `apply` has cloned. Only `failed` rows and missing or wrong-mode secrets need fixing first.
4. Run `apply`. If it stops on a failure, fix that and run `apply` again; finished work is not redone. Install the printed `authorized_keys` line on the backup target.

**Windows backup targets.** restic's own sftp backend fails against Windows OpenSSH (`OpenFile: sftp: "Bad message" (SSH_FX_BAD_MESSAGE)` while creating the repository's key), although plain sftp uploads work. Set `transport = "rclone"` with a pinned `rclone_version` and `rclone_sha256` (the release zip's SHA-256, from `SHA256SUMS`). `apply` installs rclone to `~/.local/bin/rclone`, and the script runs restic's rclone backend, which reaches the target through the same `lmf-backup` ssh alias (`ssh lmf-backup -s sftp`), so the key, user and host-key checking stay with the alias. No rclone config file is written. On a Windows target, a chrooted sftp-only user (`Match User ...` with `ChrootDirectory` and `ForceCommand internal-sftp` in `sshd_config`) replaces the printed `authorized_keys` line, and `target_path` is relative to the chroot.
5. Run `check`: every row should be `running`, `installed` or an expected writer `stopped (writer: host is elsewhere)`; a `warning` is allowed. Phones and laptops trust the local CA at `~/.config/lmf/tls/ca.crt`.
6. At cutover only: run `stop-writers` on the old host and confirm its writers are down (one host runs writers, never two), then on this machine run `start-writers --i-am-the-host`.

A container with a `port` publishes it on the LAN as `<port>:<internal_port>`. A container named as an operator's `upstream` must not set `port`: it is reached through its TLS front over the compose network, and publishing it would bypass auth (config rejects it). Set `[service.container] user = "0:0"` when a non-root image must read a mode-600 secret: under rootless Podman `0:0` is the unprivileged host user. Use `context = "<subdir>"` when the Dockerfile expects a subdirectory of the repo as its build context.

**Bind addresses.** `bind` (a list of IP literals, default `["0.0.0.0"]`) restricts where a service or an operator's TLS port is reachable. On a container with `port`, and on an `[[operator]]`, each address becomes its own publish line (`127.0.0.1:9100:8080`, `198.51.100.1:9100:8080`); the default keeps today's bare `9100:8080`. A `kind = "unit"` service cannot be told where to listen by floor_setup, so it also needs `bind_env`: the name of an environment variable that the unit receives as the comma-joined list, and that the service itself must honour. `bind` on a unit without `bind_env`, or on a timer, is a config error. Changing `bind` shows in `plan` like any other change.

**Spellbook.** An `[operator.spellbook]` table gives that operator a writable terminal (ttyd) at `https://<front>/spellbook/`. ttyd is an unauthenticated shell, so it never listens on TCP: it binds a UNIX socket at `~/.local/state/lmf/spellbook/<operator>.sock` (folder mode 700), and the operator's nginx front mounts that folder and proxies `/spellbook/` to it behind the front's TLS and basic auth, with WebSocket upgrade. The ttyd binary is pinned by `[spellbook] ttyd_version` and `ttyd_sha256` and installed to `~/.local/bin/ttyd` like restic. Each operator's ttyd runs as the standby unit `lmf-<instance>-spellbook-<operator>.service`; the `spellbook-` service-name prefix is reserved for it. The cockpit learns where Spellbook lives from its own env: set `SPELLBOOK_PATH = "/spellbook/"` in the cockpit service's `[service.env]`. `client_options` passes ttyd client options (`-t key=value`, xterm.js options such as `fontSize`, `fontFamily`, and `theme` as JSON) so the terminal can match the instance's look; `titleFixed` defaults to `Spellbook`. `css` is added to ttyd's page by the front (nginx `sub_filter`), for what xterm's theme cannot reach, such as the native scrollbar; it may not contain quotes, backslashes, `$`, `<` or `>`.

**Rebuilt upstreams restart their front.** nginx resolves its upstream's address once, at start. When `apply` rebuilds an operator's upstream container, it comes back on a new address, so `apply` also force-recreates that operator's front; without that the front answers 502 after login.

**Waiting for an address.** `[instance] wait_for_address` (optional, IPv4) adds a second wait to the podman-restart drop-in, up to 90 s for `ip -4 addr show` to list `inet <addr>/`, then starts anyway. Use it when containers publish on an address that only exists once a tunnel is up, so the publish does not fail at boot. If the wait times out ("starting anyway"), containers publishing to that address fail to bind and stay down until restarted. `apply` runs compose `up` with no wait, so apply only after the bind address exists (for example, once the tunnel is up). Unset, the drop-in is byte-identical to before.

Containers come back at boot through `podman-restart.service`. `apply` also installs a drop-in for it, `~/.config/systemd/user/podman-restart.service.d/lmf-wait-for-network.conf`, that waits up to 90 s for an IPv4 default route before starting them. A user systemd instance's `network-online.target` does not wait for the system network, so without the wait the containers can start before Wi-Fi has an address; rootless Podman then never maps `host.containers.internal`, and a container that calls a host service (the cockpit calling Marlin) times out until the stack is restarted. Seen on a Steam Deck floor host, 2026-12-05: containers at 9.3 s, Wi-Fi up at 16.9 s.
