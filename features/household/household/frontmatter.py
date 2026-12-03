"""Split a markdown note into (frontmatter dict, body). Read-only and forgiving: a note
with no fence or unreadable YAML yields {} so callers can still show the body."""
import re

import yaml

# Same fence regex as bills._split_frontmatter.
_FENCE = re.compile(r"---\r?\n(.*?\r?\n)?---[ \t]*(\r?\n|$)", re.DOTALL)


def split_frontmatter(text: str) -> tuple[dict, str]:
    m = _FENCE.match(text)
    if not m:
        return {}, text
    body = text[m.end():]
    try:
        data = yaml.safe_load(m.group(1) or "") or {}
    except (yaml.YAMLError, ValueError):
        return {}, body
    if not isinstance(data, dict):
        return {}, body
    return data, body
