"""household.yaml -> Config. Members and the seat holder come from here, never from code."""
import re
from dataclasses import dataclass, field
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import yaml

from household.journal import ACCOUNT_RE

MEMBER_RE = re.compile(r"^[a-z][a-z0-9-]*$")


class ConfigError(Exception):
    pass


@dataclass
class Config:
    members: list[str]
    seat_holder: str
    categories: list[str] = field(default_factory=list)
    shared_account: str = "assets:shared-checking"
    timezone: str | None = None            # IANA name; required only by calendar commands
    vdirsyncer_config: str | None = None   # path relative to the vault, or absolute
    sop_reader_url: str | None = None      # base URL of the SOP reader, shown as a copyable link


def load_config(vault: Path) -> Config:
    path = Path(vault) / "household.yaml"
    if not path.is_file():
        raise ConfigError(f"missing {path}")
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as e:
        raise ConfigError(f"unreadable {path}: {e}") from e
    if not isinstance(data, dict):
        raise ConfigError(f"{path} must be a mapping")
    members = data.get("members") or []
    if not isinstance(members, list) or not members:
        raise ConfigError("household.yaml: members must be a non-empty list")
    for m in members:
        if not isinstance(m, str) or not MEMBER_RE.fullmatch(m):
            raise ConfigError(f"invalid member name {m!r}: use lowercase letters, digits, hyphens")
    if len(set(members)) != len(members):
        raise ConfigError("duplicate member in members")
    seat = data.get("seat_holder")
    if seat not in members:
        raise ConfigError(f"seat_holder {seat!r} is not in members")
    categories = data.get("categories") or []
    if not isinstance(categories, list) or not all(isinstance(c, str) for c in categories):
        raise ConfigError("categories must be a list of names")
    for c in categories:
        # Categories become hledger account segments, so they get the same strict check.
        if not MEMBER_RE.fullmatch(c):
            raise ConfigError(f"invalid category name {c!r}: use lowercase letters, digits, hyphens")
    if len(set(categories)) != len(categories):
        raise ConfigError("duplicate category in categories")
    shared = data.get("shared_account") or "assets:shared-checking"
    # It is written into every journal entry, so it gets the journal's own account check.
    if not isinstance(shared, str) or not ACCOUNT_RE.fullmatch(shared):
        raise ConfigError(f"invalid shared_account {shared!r}: use lowercase segments "
                          "separated by ':' (e.g. assets:shared-checking)")
    tz = data.get("timezone")
    if tz is not None:
        if not isinstance(tz, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_+\-]*(/[A-Za-z0-9_+\-]+)*", tz):
            raise ConfigError(f"invalid timezone {tz!r}: use an IANA name such as America/Los_Angeles")
        try:
            ZoneInfo(tz)
        except (ZoneInfoNotFoundError, ValueError, OSError) as e:
            raise ConfigError(f"unknown timezone {tz!r}: use an IANA name such as "
                              "America/Los_Angeles") from e
    vdir = data.get("vdirsyncer_config")
    if vdir is not None and (not isinstance(vdir, str) or not vdir.strip()
                             or "\n" in vdir or "\0" in vdir):
        raise ConfigError("vdirsyncer_config must be a file path")
    reader = data.get("sop_reader_url")
    if reader is not None and (not isinstance(reader, str)
                               or not re.fullmatch(r"https?://[^\s<>\"'`]+", reader.strip())):
        raise ConfigError("sop_reader_url must be an http(s) address such as http://gretchen.lan:7860")
    return Config(
        members=list(members),
        seat_holder=seat,
        categories=list(categories),
        shared_account=shared,
        timezone=tz,
        vdirsyncer_config=vdir.strip() if vdir else None,
        sop_reader_url=reader.strip().rstrip("/") if reader else None,
    )
