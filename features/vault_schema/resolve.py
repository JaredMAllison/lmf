"""Resolve a note to a registered type. Pure, no I/O."""
from dataclasses import dataclass
from fnmatch import fnmatchcase


@dataclass(frozen=True)
class Resolution:
    type_name: str | None   # registered type, or None when unregistered
    source: str             # "match" | "field" | "legacy" | "unregistered"
    raw: str | None         # the note's raw `type:` value, if any


def resolve_type(registry, rel_path, fm):
    """Resolution order (FR-010): match rule, type field, legacy name, unregistered."""
    raw = None
    if fm is not None and fm.get("type") is not None:
        raw = str(fm["type"])
    for spec in registry.types.values():
        for pattern in spec.match:
            if fnmatchcase(rel_path, pattern):
                return Resolution(spec.name, "match", raw)
    if raw is not None:
        if raw in registry.types:
            return Resolution(raw, "field", raw)
        legacy = registry.legacy_name_map()
        if raw in legacy:
            return Resolution(legacy[raw], "legacy", raw)
    return Resolution(None, "unregistered", raw)
