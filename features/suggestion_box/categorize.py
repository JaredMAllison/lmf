"""Path -> category. Spec §6.6.

Path prefixes get every directory right except Decisions/, which holds both
service content (marlin-adr-002, governing assistant behaviour) and project
content (ttf-adr-006). A `lens:` frontmatter key overrides the path rule there.
"""
from __future__ import annotations

from pathlib import Path

VALID = ("Projects", "Tasks", "Roadmaps", "ADRs", "Memories",
         "Operator Files", "Insights", "Daily", "Other")

_PREFIXES = (
    ("System/Memory/", "Memories"),
    ("System/Users/", "Operator Files"),
    ("Decisions/", "ADRs"),
    ("Projects/", "Projects"),
    ("Tasks/", "Tasks"),
    ("Insights/", "Insights"),
    ("Daily/", "Daily"),
)


def _lens_override(path: str, vault_path: Path) -> str | None:
    """Read only the frontmatter block; never load the whole file."""
    full = Path(vault_path) / path
    try:
        with full.open("r", encoding="utf-8", errors="replace") as fh:
            if fh.readline().strip() != "---":
                return None
            for _ in range(40):
                line = fh.readline()
                if not line or line.strip() == "---":
                    return None
                if line.startswith("lens:"):
                    value = line.split(":", 1)[1].strip().strip("\"'")
                    return value if value in VALID else None
    except (OSError, UnicodeDecodeError):
        return None
    return None


def categorize(path: str, vault_path: Path) -> str:
    override = _lens_override(path, vault_path)
    if override:
        return override
    if path.endswith("-roadmap.md"):
        return "Roadmaps"
    for prefix, name in _PREFIXES:
        if path.startswith(prefix):
            return name
    return "Other"
