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
`skipped (<reason>)`, `warning (<reason>)`, `failed (<reason>)`.

No secret content is ever printed; only secret names and file modes.

## Config reference

The reference is [`example.toml`](example.toml): every key is there with a
placeholder value and a comment saying what it is. Copy it and edit. It is
not duplicated here so the two cannot drift. Unknown keys are rejected.

## Rebuild under stress

1. Copy `example.toml` to a new file and fill in the instance, repos and secrets; put each secret in its file with mode 600.
2. Run `plan` and read it; fix any `failed` or `skipped` row it shows.
3. Run `apply`. If it stops on a failure, fix that and run `apply` again; finished work is not redone.
4. Run `check` and confirm every row is `running`, `unchanged` or an expected writer `stopped`.
5. At cutover only, on the one machine that is the host, run `start-writers --i-am-the-host`.
