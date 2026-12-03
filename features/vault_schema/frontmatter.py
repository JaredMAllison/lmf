"""Frontmatter and wikilink parsing. Pure functions, no I/O."""
import re

import yaml

# [[target]], [[target#heading]], [[target|alias]], ![[embed]]
WIKILINK = re.compile(r"!?\[\[([^\]|#]+)(?:#[^\]|]*)?(?:\|[^\]]*)?\]\]")


def _split(text):
    """Return (yaml_block | None, error | None). None block means no frontmatter."""
    if text.startswith("﻿"):
        text = text[1:]
    text = text.replace("\r\n", "\n")
    if not text.startswith("---\n"):
        return None, None
    # Search from index 3 so an empty block ('---\n---') closes at the first newline.
    end = text.find("\n---", 3)
    if end == -1:
        return None, "unterminated frontmatter"
    return text[4:end], None


def parse_frontmatter(text):
    """Parse a note's YAML frontmatter.

    Returns (mapping, None) on success, (None, None) when the note has no
    frontmatter, and (None, error) when it has frontmatter that cannot be read.
    """
    block, err = _split(text)
    if err:
        return None, err
    if block is None:
        return None, None
    try:
        data = yaml.safe_load(block)
    except Exception as exc:  # YAMLError, and ValueError for impossible dates like 2026-02-30
        return None, "yaml error: " + (str(exc).splitlines() or [type(exc).__name__])[0]
    if data is None:
        return {}, None
    if not isinstance(data, dict):
        return None, "frontmatter not a mapping"
    return {str(k): v for k, v in data.items()}, None


def extract_links(value):
    """Wikilink targets in a frontmatter value (str, or arbitrarily nested list)."""
    if isinstance(value, str):
        return [m.strip() for m in WIKILINK.findall(value)]
    if isinstance(value, list):
        out = []
        for item in value:
            out.extend(extract_links(item))
        return out
    return []
