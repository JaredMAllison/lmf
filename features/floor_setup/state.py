"""Floor role state: ~/.config/lmf/floor-state.toml (standby or host)."""
from __future__ import annotations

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
