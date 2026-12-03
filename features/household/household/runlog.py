"""Append-only run log: one JSON line per CLI invocation, for troubleshooting.

The calendar state file and the journal record only *current* state. This log records how it
got there: what ran, with which flags, and what happened. It must never change a command's
result, so writing it is best-effort (see `finish`).
"""
import json
import os
import sys
import uuid
from datetime import date, datetime
from pathlib import Path

LOG_RELPATH = Path("Logs") / "household.log"
STDERR_TAIL = 2000


ARG_MAX = 200


def clip(text: str, cap: int) -> str:
    return text if len(text) <= cap else text[:cap] + f"…(+{len(text) - cap} chars)"


def tail(text: str, cap: int = STDERR_TAIL) -> str:
    return text if len(text) <= cap else text[-cap:]


def _plain(value):
    """Make an argparse value JSON-safe: Paths and dates become strings."""
    if isinstance(value, (Path, date, datetime)):
        return str(value)
    if isinstance(value, (list, tuple, set)):
        return [_plain(v) for v in value]
    if isinstance(value, dict):
        return {str(k): _plain(v) for k, v in value.items()}
    if isinstance(value, str):
        return clip(value, ARG_MAX)
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return str(value)


def command_name(args) -> str:
    parts = [getattr(args, "command", None), getattr(args, "event_command", None),
             getattr(args, "calendar_command", None)]
    return " ".join(p for p in parts if p)


class RunLog:
    """Collects one invocation's facts. Handlers add to `outcome`; `main` finishes it."""

    def __init__(self, args):
        self.run_id = uuid.uuid4().hex[:12]
        self.command = command_name(args)
        self.args = {k: _plain(v) for k, v in vars(args).items()
                     if k not in ("func", "runlog")}
        self.outcome: dict = {}
        self.status: str | None = None    # set by a handler to override (e.g. "error")
        self.message = ""

    def record(self, status: str, exit_code: int, message: str = "") -> dict:
        return {"ts": datetime.now().astimezone().isoformat(timespec="seconds"),
                "run_id": self.run_id, "command": self.command, "args": self.args,
                "status": status, "exit_code": exit_code, "message": tail(message),
                "outcome": _plain(self.outcome)}


def append_run(vault, record: dict) -> None:
    """Append ONE JSON line to <vault>/Logs/household.log; never rewrites or truncates."""
    path = Path(vault) / LOG_RELPATH
    path.parent.mkdir(parents=True, exist_ok=True)
    line = (json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n").encode(
        "utf-8", errors="backslashreplace")
    fd = os.open(path, os.O_APPEND | os.O_CREAT | os.O_WRONLY, 0o644)
    try:
        view = memoryview(line)
        while view:                    # os.write may write less than asked
            view = view[os.write(fd, view):]
        os.fsync(fd)
    finally:
        os.close(fd)


def finish(log: RunLog, vault, status: str, exit_code: int, message: str = "") -> None:
    """Write the record. A logging failure warns on stderr and nothing else."""
    if log.status:
        status = log.status
    message = log.message or message
    try:
        if not Path(vault).is_dir():       # never create a vault directory just to log into it
            return
        append_run(vault, log.record(status, exit_code, message))
    except Exception as e:             # logging must never change or mask a command's result
        print(f"warning: could not write {LOG_RELPATH.as_posix()}: {e}", file=sys.stderr)


def note(args, **fields) -> None:
    """Add outcome fields from a handler (no-op when the handler runs without a RunLog)."""
    log = getattr(args, "runlog", None)
    if log is not None:
        log.outcome.update(fields)
