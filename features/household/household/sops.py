"""Read-only access to SOP notes in <vault>/SOPs/: load, group by domain, search."""
from dataclasses import dataclass
from pathlib import Path

from household.frontmatter import split_frontmatter

OTHER = "Other"


@dataclass
class Sop:
    name: str
    title: str
    domain: str
    updated: str | None
    status: str | None
    body: str


@dataclass
class Hit:
    sop: Sop
    lines: list[str]


def _heading_title(body: str) -> str | None:
    for line in body.splitlines():
        if line.startswith("# "):
            return line[2:].strip() or None
    return None


def _text(value) -> str | None:
    if value is None or value == "":
        return None
    return str(value)


def _status(value) -> str | None:
    text = _text(value)
    return text.strip().lower() or None if text else None


def load_sops(vault: Path) -> list[Sop]:
    root = Path(vault) / "SOPs"
    if not root.is_dir():
        return []
    sops = []
    for path in root.iterdir():
        if path.name.startswith(("_", ".")) or path.suffix != ".md":
            continue
        try:
            path.name.encode("utf-8")
        except UnicodeEncodeError:  # non-UTF-8 file name: cannot be addressed or shown safely
            continue
        if not path.is_file():  # directories, FIFOs (read would block), broken symlinks
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue  # unreadable file or broken symlink: skip it, list the rest
        fm, body = split_frontmatter(text)
        sops.append(Sop(
            name=path.name,
            title=_text(fm.get("title")) or _heading_title(body) or path.stem,
            domain=_text(fm.get("domain")) or OTHER,
            updated=_text(fm.get("updated")),
            status=_status(fm.get("status")),
            body=body,
        ))
    return sorted(sops, key=lambda s: s.name)


def find_sop(sops: list[Sop], name: str) -> Sop | None:
    for sop in sops:
        if sop.name == name:
            return sop
    return None


def _visible(sops: list[Sop], include_retired: bool) -> list[Sop]:
    return [s for s in sops if include_retired or s.status != "retired"]


def group_by_domain(sops: list[Sop], include_retired: bool = False) -> list[tuple[str, list[Sop]]]:
    groups: dict[str, list[Sop]] = {}
    for sop in _visible(sops, include_retired):
        groups.setdefault(sop.domain, []).append(sop)
    domains = sorted((d for d in groups if d != OTHER), key=str.lower)
    if OTHER in groups:
        domains.append(OTHER)
    return [(d, groups[d]) for d in domains]


def search(sops: list[Sop], query: str, include_retired: bool = False) -> list[Hit]:
    words = query.lower().split()
    if not words:
        return []
    ranked = []
    for sop in _visible(sops, include_retired):
        title = sop.title.lower()
        haystack = f"{title}\n{sop.domain.lower()}\n{sop.body.lower()}"
        if not all(w in haystack for w in words):
            continue
        title_hits = sum(1 for w in words if w in title)
        occurrences = sum(haystack.count(w) for w in words)
        lines = [ln.strip() for ln in sop.body.splitlines()
                 if any(w in ln.lower() for w in words)][:3]
        ranked.append(((-title_hits, -occurrences, sop.name), Hit(sop, lines)))
    ranked.sort(key=lambda r: r[0])
    return [hit for _, hit in ranked]
