"""Floor role state: ~/.config/lmf/floor-state.toml (standby or host)."""
from __future__ import annotations

import json
import os
import tempfile
import tomllib
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

Role = Literal["standby", "host"]


def _path(home: Path) -> Path:
    return home / ".config" / "lmf" / "floor-state.toml"


def _load_role(home: Path) -> tuple[Role, bool]:
    """(role, unreadable). A missing file is standby; a corrupt one is standby too."""
    p = _path(home)
    if not p.exists():
        return "standby", False
    try:
        role = tomllib.loads(p.read_text()).get("role", "standby")
    except (OSError, ValueError):  # TOMLDecodeError and UnicodeDecodeError are ValueErrors
        return "standby", True
    return ("host" if role == "host" else "standby"), False


def read_role(home: Path) -> Role:
    return _load_role(home)[0]


def role_unreadable(home: Path) -> bool:
    """True when the state file exists but cannot be parsed (treated as standby)."""
    return _load_role(home)[1]


def _write_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
    try:
        with os.fdopen(fd, "w") as f:
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def write_role(home: Path, role: Role) -> None:
    if role not in ("standby", "host"):
        raise ValueError(f"role must be 'standby' or 'host', got {role!r}")
    changed = datetime.now(timezone.utc).isoformat(timespec="seconds")
    _write_atomic(_path(home), f'role = "{role}"\nchanged = "{changed}"\n')


def _stamp_path(home: Path) -> Path:
    return home / ".config" / "lmf" / "floor-build-stamp.json"


def read_stamp(home: Path) -> dict:
    """Container build stamp: built commits, build-spec digests, last `up` digest, front digests."""
    p = _stamp_path(home)
    try:
        data = json.loads(p.read_text())
    except (OSError, ValueError):
        return {"built": {}, "up": "", "fronts": {}, "spec": {}}
    if not isinstance(data, dict):
        return {"built": {}, "up": "", "fronts": {}, "spec": {}}
    built = data.get("built")
    return {"built": built if isinstance(built, dict) else {},
            "up": data.get("up") if isinstance(data.get("up"), str) else "",
            "fronts": data.get("fronts") if isinstance(data.get("fronts"), dict) else {},
            "spec": data.get("spec") if isinstance(data.get("spec"), dict) else {}}


def write_stamp(home: Path, stamp: dict) -> None:
    _write_atomic(_stamp_path(home), json.dumps(stamp, indent=1, sort_keys=True) + "\n")
