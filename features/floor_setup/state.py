"""Floor role state: ~/.config/lmf/floor-state.toml (standby or host)."""
from __future__ import annotations

import json
import tomllib
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

Role = Literal["standby", "host"]


def _path(home: Path) -> Path:
    return home / ".config" / "lmf" / "floor-state.toml"


def read_role(home: Path) -> Role:
    p = _path(home)
    if not p.exists():
        return "standby"
    role = tomllib.loads(p.read_text()).get("role", "standby")
    return "host" if role == "host" else "standby"


def write_role(home: Path, role: Role) -> None:
    if role not in ("standby", "host"):
        raise ValueError(f"role must be 'standby' or 'host', got {role!r}")
    p = _path(home)
    p.parent.mkdir(parents=True, exist_ok=True)
    changed = datetime.now(timezone.utc).isoformat(timespec="seconds")
    p.write_text(f'role = "{role}"\nchanged = "{changed}"\n')


def _stamp_path(home: Path) -> Path:
    return home / ".config" / "lmf" / "floor-build-stamp.json"


def read_stamp(home: Path) -> dict:
    """Container build stamp: {"built": {service: commit}, "up": <digest>}."""
    p = _stamp_path(home)
    try:
        data = json.loads(p.read_text())
    except (OSError, ValueError):
        return {"built": {}, "up": "", "fronts": {}}
    if not isinstance(data, dict):
        return {"built": {}, "up": "", "fronts": {}}
    built = data.get("built")
    return {"built": built if isinstance(built, dict) else {},
            "up": data.get("up") if isinstance(data.get("up"), str) else "",
            "fronts": data.get("fronts") if isinstance(data.get("fronts"), dict) else {}}


def write_stamp(home: Path, stamp: dict) -> None:
    p = _stamp_path(home)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(stamp, indent=1, sort_keys=True) + "\n")
