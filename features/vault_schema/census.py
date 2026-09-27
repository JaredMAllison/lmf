"""Walk a vault, resolve and validate every note. The only module that reads the vault."""
import os
from collections import Counter
from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import Path

from features.vault_schema.frontmatter import extract_links, parse_frontmatter
from features.vault_schema.linkindex import LinkIndex
from features.vault_schema.resolve import resolve_type
from features.vault_schema.validate import validate_note


@dataclass
class NoteRecord:
    path: str
    fm: dict | None
    parse_error: str | None


@dataclass
class CensusResult:
    notes: list
    others: list
    resolutions: dict
    findings: list
    raw_type_counts: Counter
    type_counts: Counter
    link_edges: Counter


def _join(rel_dir, name):
    return name if rel_dir == "." else f"{rel_dir}/{name}"


def _excluded(rel_dir_path, exclude):
    name = rel_dir_path.rsplit("/", 1)[-1]
    return any(fnmatchcase(rel_dir_path, p) or fnmatchcase(name, p) for p in exclude)


def walk_vault(root, exclude):
    """Yield (rel_path, is_markdown) for regular files, sorted, deterministic."""
    root = Path(root)
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        rel_dir = Path(dirpath).relative_to(root).as_posix()
        dirnames[:] = sorted(
            d for d in dirnames
            if not d.startswith(".")
            and not os.path.islink(os.path.join(dirpath, d))
            and not _excluded(_join(rel_dir, d), exclude)
        )
        for fn in sorted(filenames):
            if os.path.islink(os.path.join(dirpath, fn)):
                continue
            yield _join(rel_dir, fn), fn.endswith(".md")


def read_note(root, rel_path):
    try:
        text = (Path(root) / rel_path).read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return NoteRecord(rel_path, None, f"unreadable: {exc.strerror or exc}")
    fm, err = parse_frontmatter(text)
    return NoteRecord(rel_path, fm, err)


def scan_vault(root, registry):
    notes, others = [], []
    for rel, is_md in walk_vault(root, registry.exclude):
        if is_md:
            notes.append(read_note(root, rel))
        else:
            others.append(rel)
    resolutions = {n.path: resolve_type(registry, n.path, n.fm) for n in notes}
    index = LinkIndex(
        [(n.path, resolutions[n.path].type_name) for n in notes] + [(o, None) for o in others]
    )
    return notes, others, resolutions, index


def run_census(root, registry):
    notes, others, resolutions, index = scan_vault(root, registry)
    findings, edges = [], Counter()
    for note in notes:
        res = resolutions[note.path]
        findings.extend(validate_note(registry, note.path, note.fm, note.parse_error, res, index))
        if res.type_name is None or not note.fm:
            continue
        for fname, fspec in registry.types[res.type_name].fields.items():
            if fspec.datatype != "link":
                continue
            for target in extract_links(note.fm.get(fname)):
                hits = index.lookup(target)
                if len(hits) == 1:
                    edges[(res.type_name, fname, hits[0][1] or "(unregistered)")] += 1
    return CensusResult(
        notes=notes,
        others=others,
        resolutions=resolutions,
        findings=findings,
        raw_type_counts=Counter(r.raw for r in resolutions.values() if r.raw is not None),
        type_counts=Counter(r.type_name for r in resolutions.values() if r.type_name),
        link_edges=edges,
    )
