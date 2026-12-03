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
        t_noext = t[:-3] if t.endswith(".md") else t
        hits = list(self._by_stem.get(t_noext.split("/")[-1], []))
        if "/" in t_noext:
            # A folder path only matches notes in that folder, like Obsidian.
            suffix = "/" + t_noext
            hits = [h for h in hits if _noext("/" + h[0].lower()).endswith(suffix)]
        return hits


def _noext(path):
    return path[:-3] if path.endswith(".md") else path
