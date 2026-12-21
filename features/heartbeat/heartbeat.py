"""heartbeat: watch other machines and send one alert when one goes down, one when it is back.

The rupture system's heartbeat (docs/specs/2026-05-27-rupture-system-design.md), aimed at nodes
first. Run it every minute from a timer on each host; each host lists the *others* as subjects,
never itself. Per subject: up -> suspect (first failure) -> down (failures sustained for
down_after_s) -> up (first success). Only the down and back edges send, through sos_gateway.
State persists in <state_dir>/<name>.json, so a restart never resends. Stdlib only.

Config (TOML):
    title = "Home"                      # first word of every message; default "Heartbeat"
    state_dir = "~/.local/state/lmf/heartbeat"
    down_after_s = 180
    sos_config = "~/.config/lmf/sos.toml"
    [[subject]]
    name = "the other host"
    url = "http://192.0.2.10:8080/"   # or tcp://host:port
    [deadman]                           # optional: an off-site dead-man switch
    url_secret = "~/.config/lmf/secrets/deadman-url"   # mode 600; the ping URL is a secret
    self_check = "http://127.0.0.1:8080/"              # optional: ping only when this answers
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import socket
import stat
import sys
import time
import tomllib
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

DEFAULT_TITLE = "Heartbeat"
MAX_QUIET_S = 24 * 3600  # a quiet window never lasts longer than a day


def step(prev: dict, ok: bool, now: float, down_after: float) -> tuple[dict, str | None]:
    """Advance one subject's state by one check. Pure. Returns (state, "down" | "back" | None)."""
    status = prev.get("status", "up")
    if ok:
        return {"status": "up"}, ("back" if status == "down" else None)
    if status == "up":
        return {"status": "suspect", "since": now}, None
    if status == "suspect":
        since = prev.get("since", now)
        if now - since >= down_after:
            return {"status": "down", "since": since, "down_at": now}, "down"
        return {"status": "suspect", "since": since}, None
    return dict(prev), None  # already down: say nothing more


def probe(url: str, timeout: float = 10) -> bool:
    """http(s): GET answers 2xx/3xx. tcp://host:port: the connection opens."""
    parts = urlsplit(url)
    if parts.scheme in ("http", "https"):
        try:
            with urllib.request.urlopen(url, timeout=timeout) as r:
                return 200 <= r.status < 400
        except (urllib.error.URLError, OSError, ValueError):
            return False
    if parts.scheme == "tcp":
        try:
            with socket.create_connection((parts.hostname, parts.port), timeout=timeout):
                return True
        except (OSError, TypeError, ValueError):
            return False
    raise ValueError(f"unsupported probe scheme: {parts.scheme!r}")


def quiet_until(path: Path, now: float) -> float:
    """Epoch until which alerts for a subject are suppressed; 0 if none, unreadable, not a
    finite number, or further ahead than MAX_QUIET_S (a bad file must never silence forever)."""
    try:
        until = float(path.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return 0
    return until if math.isfinite(until) and until <= now + MAX_QUIET_S else 0


def message(name: str, event: str, state: dict, now: float, title: str = DEFAULT_TITLE) -> str:
    if event == "down":
        at = datetime.fromtimestamp(state.get("since", now)).strftime("%H:%M")
        return f"{title}: {name} stopped answering at {at}."
    minutes = max(1, round((now - state.get("since", now)) / 60))
    return f"{title}: {name} is back (down {minutes} min)."


# --- I/O -----------------------------------------------------------------------------

_LOOPBACK = {"127.0.0.1", "localhost", "::1"}


def _read_secret(path: Path) -> str:
    """First non-blank line of a mode-600 file. Refuses group/other access, like sos_gateway."""
    st = path.stat()
    if st.st_mode & (stat.S_IRWXG | stat.S_IRWXO):
        raise PermissionError(f"{path} must be mode 600")
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            return line.strip()
    raise ValueError(f"{path} is empty")


def deadman(cfg: dict, timeout: float = 10) -> str:
    """Ping an off-site dead-man switch, so something outside notices when this host goes quiet.

    The heartbeat's other half: subjects watch *other* hosts; this lets an outside service watch
    *this* one, including a power or internet loss that takes every host in the house down. With a
    `self_check` URL it pings only while that answers, so a hung service alerts as well as a dead
    host. The ping URL is a secret (whoever holds it can keep the check quiet): it is read from a
    mode-600 file and never printed. Returns "off", "skipped" or "pinged"; raises on failure.
    """
    dm = cfg.get("deadman")
    if not dm:
        return "off"
    self_check = dm.get("self_check")
    if self_check and not probe(self_check, timeout=timeout):
        return "skipped"
    url = _read_secret(Path(dm["url_secret"]).expanduser())
    parts = urlsplit(url)
    if not (parts.scheme == "https" or (parts.scheme == "http" and parts.hostname in _LOOPBACK)):
        raise ValueError("deadman url must be https")
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            if not 200 <= r.status < 300:
                raise RuntimeError(f"ping answered {r.status}")
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"ping answered {e.code}") from None
    except (urllib.error.URLError, OSError) as e:
        reason = getattr(e, "reason", e)
        raise RuntimeError(f"ping failed ({type(reason).__name__})") from None
    return "pinged"

def _safe_name(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]", "_", name)


def _load_state(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {"status": "up"}
    except (OSError, ValueError):
        return {"status": "up"}


def _save_state(path: Path, state: dict) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state), encoding="utf-8")
    os.replace(tmp, path)


def _sender(sos_config: Path):
    mode = os.environ.get("HEARTBEAT_SEND", "")
    if mode.startswith("record:"):  # tests: append the line to a file instead of sending
        def record(body: str, title: str) -> None:
            with open(mode[len("record:"):], "a", encoding="utf-8") as f:
                f.write(body + "\n")
        return record
    if mode == "fail":  # tests: a sender that always fails
        def fail(body: str, title: str) -> None:
            raise RuntimeError("test sender")
        return fail
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "sos_gateway"))
    from sos_gateway import send_from_config
    return lambda body, title: send_from_config(sos_config, title, body)


def _load_config(path: Path) -> dict:
    cfg = tomllib.loads(path.expanduser().read_text(encoding="utf-8"))
    cfg["state_dir"] = Path(cfg.get("state_dir", "~/.local/state/lmf/heartbeat")).expanduser()
    cfg["sos_config"] = Path(cfg.get("sos_config", "~/.config/lmf/sos.toml")).expanduser()
    return cfg


def check(cfg: dict, now: float) -> None:
    """Probe every subject once. An edge becomes a pending message, saved before sending and
    cleared only once sent, so a failed send (mail outage) is retried on the next run and a
    restart never sends twice. A newer edge replaces an undelivered older one."""
    state_dir: Path = cfg["state_dir"]
    state_dir.mkdir(parents=True, exist_ok=True)
    down_after = float(cfg.get("down_after_s", 180))
    title = str(cfg.get("title", DEFAULT_TITLE))
    send = None
    for subj in cfg.get("subject", []):
        name = subj["name"]
        try:
            ok = probe(subj["url"])
            path = state_dir / f"{_safe_name(name)}.json"
            prev = _load_state(path)
            state, event = step(prev, ok, now, down_after)
            pending = prev.get("pending")
            if event:
                quiet = quiet_until(state_dir / f"{_safe_name(name)}.quiet", now) > now
                # "back" is measured from the outage's first failure, which only the previous state holds.
                pending = None if quiet else message(name, event, state if event == "down" else prev, now, title)
            if pending:
                state["pending"] = pending
            _save_state(path, state)
            if not pending:
                continue
            try:
                send = send or _sender(cfg["sos_config"])
                send(pending, title)
                print(f"heartbeat: sent: {pending}")
                state.pop("pending", None)
                _save_state(path, state)
            except Exception as e:  # noqa: BLE001 - kept pending; retried next run
                print(f"heartbeat: send failed ({type(e).__name__}: {e}); will retry")
        except Exception as e:  # noqa: BLE001 - one bad subject never stops the others
            print(f"heartbeat: {name}: {type(e).__name__}: {e}")
    try:
        if deadman(cfg) == "skipped":
            print("heartbeat: deadman: self check failed, not pinging")
    except Exception as e:  # noqa: BLE001 - never echo the ping URL
        print(f"heartbeat: deadman: {type(e).__name__}: {e}")


def _duration(text: str) -> int:
    m = re.fullmatch(r"(\d+)([mh])", text)
    if not m:
        raise ValueError(text)
    return int(m.group(1)) * (60 if m.group(2) == "m" else 3600)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="heartbeat.py", description="Watch other machines; alert on down and back.")
    ap.add_argument("--config", required=True, type=Path)
    ap.add_argument("--now", type=float, help="override the clock, epoch seconds (tests)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check", help="probe every subject once; send on down/back edges")
    q = sub.add_parser("quiet", help="suppress a subject's alerts for a while (planned reboot)")
    q.add_argument("name")
    q.add_argument("duration", help="like 15m or 2h")
    args = ap.parse_args(argv)
    now = args.now if args.now is not None else time.time()
    cfg = _load_config(args.config)

    if args.cmd == "check":
        check(cfg, now)
        return 0

    names = [s["name"] for s in cfg.get("subject", [])]
    if args.name not in names:
        print(f"quiet: no subject {args.name!r} (have: {', '.join(names)})", file=sys.stderr)
        return 2
    try:
        seconds = _duration(args.duration)
    except ValueError:
        print("quiet: duration looks like 15m or 2h", file=sys.stderr)
        return 2
    if seconds > MAX_QUIET_S:
        print("quiet: at most 24h", file=sys.stderr)
        return 2
    cfg["state_dir"].mkdir(parents=True, exist_ok=True)
    until = now + seconds
    (cfg["state_dir"] / f"{_safe_name(args.name)}.quiet").write_text(f"{until:.0f}\n", encoding="utf-8")
    print(f"quiet: {args.name} until {datetime.fromtimestamp(until).strftime('%H:%M')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
