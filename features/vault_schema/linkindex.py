"""Resolve wikilink targets to vault files the way Obsidian does. Pure, no I/O."""
from collections import defaultdict
from pathlib import PurePosixPath


class LinkIndex:
    def __init__(self, entries):
        self._by_path = {}
        self._by_stem = defaultdict(list)
        for rel, type_name in entries:
            p = PurePosixPath(rel)
            entry = (rel, type_name)
            self._by_path[str(p).lower()] = entry
            if p.suffix == ".md":
                self._by_path[str(p.with_suffix("")).lower()] = entry
                self._by_stem[p.stem.lower()].append(entry)
            else:
                self._by_stem[p.name.lower()].append(entry)

    def lookup(self, target):
        """[] = dangling, one entry = resolved, several = ambiguous."""
        t = target.strip().lower()
        if t in self._by_path:
            return [self._by_path[t]]
        key = t.split("/")[-1]
        if key.endswith(".md"):
            key = key[:-3]
        return list(self._by_stem.get(key, []))
