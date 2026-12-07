# heartbeat

The rupture system's heartbeat (`docs/specs/2026-05-27-rupture-system-design.md`), aimed at **nodes**
first: when another machine stops answering, send one alert; when it answers again, send one more.
An instance's topology decision may name the node monitor and the rupture detector as one primitive;
this is that primitive's first subject. Stdlib only (Python 3.11+). Sends through `../sos_gateway`.

## How it decides

Per subject, once per run:

| State | On failure | On success |
|---|---|---|
| `up` | → `suspect` (clock starts) | stays `up` |
| `suspect` | → `down` once failures have lasted `down_after_s`; **sends "stopped answering"** | → `up`, clock cleared |
| `down` | stays `down`, silent | → `up`; **sends "is back"** |

- A blip shorter than `down_after_s` (default 180) never pages.
- State is saved **before** sending, in `<state_dir>/<name>.json`, with the message marked pending.
  It's cleared only once sent, so a restart never sends twice and a failed send (mail outage) is
  retried every run until it goes. A newer edge replaces an undelivered older one.
- Messages: `<title>: <name> stopped answering at HH:MM.` (time of the first failed check) and
  `<title>: <name> is back (down N min).`

## Config

```toml
title = "Home"                            # first word of each message; default "Heartbeat"
state_dir = "~/.local/state/lmf/heartbeat"
down_after_s = 180
sos_config = "~/.config/lmf/sos.toml"     # see ../sos_gateway

[[subject]]
name = "the other host"
url = "http://192.0.2.10:8080/"           # GET answers 2xx/3xx
[[subject]]
name = "a box with only ssh"
url = "tcp://192.0.2.11:22"               # the connection opens
```

**Each host lists the other hosts, never itself.** Watch in both directions so one dead machine can
never silence the alert.

## Commands

```sh
python3 heartbeat.py --config ~/.config/lmf/heartbeat.toml check            # run every minute
python3 heartbeat.py --config ~/.config/lmf/heartbeat.toml quiet NAME 15m   # planned reboot
```

`check` always exits 0 and prints one line per send or error. `quiet` writes `<state_dir>/<name>.quiet`
(an expiry); the state machine keeps running underneath, so "is back" still arrives after a quiet
outage outlasts the window. Quiet is at most 24h; a quiet file that is unreadable, not a finite number, or more than 24h ahead counts as no quiet, so a bad file can never silence a subject for good.

## Timer (systemd user unit)

```ini
# heartbeat.service
[Service]
Type=oneshot
ExecStart=/usr/bin/python3 %h/git/lmf/features/heartbeat/heartbeat.py --config %h/.config/lmf/heartbeat.toml check
# heartbeat.timer
[Timer]
OnCalendar=*:*:00
[Install]
WantedBy=timers.target
```
