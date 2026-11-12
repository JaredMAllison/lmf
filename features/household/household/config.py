"""household.yaml -> Config. Members and the seat holder come from here, never from code."""
import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

MEMBER_RE = re.compile(r"^[a-z][a-z0-9-]*$")


class ConfigError(Exception):
    pass


@dataclass
class Config:
    members: list[str]
    seat_holder: str
    categories: list[str] = field(default_factory=list)
    shared_account: str = "assets:shared-checking"


def load_config(vault: Path) -> Config:
    path = Path(vault) / "household.yaml"
    if not path.is_file():
        raise ConfigError(f"missing {path}")
    try:
        data = yaml.safe_load(path.read_text()) or {}
    except yaml.YAMLError as e:
        raise ConfigError(f"unreadable {path}: {e}") from e
    if not isinstance(data, dict):
        raise ConfigError(f"{path} must be a mapping")
    members = data.get("members") or []
    if not isinstance(members, list) or not members:
        raise ConfigError("household.yaml: members must be a non-empty list")
    for m in members:
        if not isinstance(m, str) or not MEMBER_RE.match(m):
            raise ConfigError(f"invalid member name {m!r}: use lowercase letters, digits, hyphens")
    seat = data.get("seat_holder")
    if seat not in members:
        raise ConfigError(f"seat_holder {seat!r} is not in members")
    categories = data.get("categories") or []
    if not isinstance(categories, list) or not all(isinstance(c, str) for c in categories):
        raise ConfigError("categories must be a list of names")
    return Config(
        members=list(members),
        seat_holder=seat,
        categories=list(categories),
        shared_account=data.get("shared_account") or "assets:shared-checking",
    )
