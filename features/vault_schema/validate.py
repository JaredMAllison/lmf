"""Validate one note against its registered type. Pure, no I/O (FR-012)."""
import datetime
import re
from dataclasses import asdict, dataclass

from features.vault_schema.frontmatter import extract_links

INFORMATIONAL = frozenset({"legacy", "unknown-field"})
ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


@dataclass(frozen=True)
class Finding:
    path: str
    type: str | None
    kind: str
    field: str | None
    detail: str
    suggested_fix: str | None = None

    @property
    def informational(self):
        return self.kind in INFORMATIONAL

    def to_dict(self):
        return asdict(self)


def validate_note(registry, rel_path, fm, parse_error, resolution, link_index):
    if parse_error:
        return [Finding(rel_path, None, "parse-error", None, parse_error)]
    if resolution.type_name is None:
        if fm is None:
            detail = "no frontmatter"
        elif resolution.raw is None:
            detail = "no type field"
        else:
            detail = f"type {resolution.raw!r} is not registered"
        return [Finding(rel_path, None, "unregistered-type", None, detail)]

    spec = registry.types[resolution.type_name]
    fm = fm or {}
    findings = []
    if resolution.source == "legacy":
        findings.append(Finding(
            rel_path, spec.name, "legacy", "type",
            f"type {resolution.raw!r} is a legacy name for {spec.name!r}",
            f"type: {spec.name}",
        ))
    for old, new in spec.legacy_fields.items():
        if old in fm:
            findings.append(Finding(
                rel_path, spec.name, "legacy", old,
                f"field {old!r} is legacy for {new!r}", f"rename {old} -> {new}",
            ))
    for name, fspec in spec.fields.items():
        value = fm.get(name)
        if value is None:
            if fspec.required:
                findings.append(Finding(
                    rel_path, spec.name, "missing-required", name,
                    f"required field {name!r} is missing",
                ))
            continue
        findings.extend(_check_value(rel_path, spec, fspec, value, link_index))
    declared = set(spec.fields) | set(spec.legacy_fields) | {"type"}
    for key in fm:
        if key not in declared:
            findings.append(Finding(
                rel_path, spec.name, "unknown-field", key,
                f"field {key!r} is not declared for type {spec.name!r}",
            ))
    return findings


def _check_value(path, spec, fspec, value, link_index):
    if isinstance(value, list) and not fspec.is_list:
        return [Finding(path, spec.name, "bad-datatype", fspec.name,
                        f"field {fspec.name!r} is a list but is declared single-valued")]
    items = value if isinstance(value, list) else [value]
    out = []
    for item in items:
        if item is not None:
            out.extend(_check_item(path, spec, fspec, item, link_index))
    return out


def _check_item(path, spec, fspec, item, link_index):
    datatype = fspec.datatype
    if datatype == "enum":
        text = str(item)
        if text in fspec.values:
            return []
        replacement = spec.legacy_values.get(fspec.name, {}).get(text)
        if replacement is not None:
            return [Finding(path, spec.name, "legacy", fspec.name,
                            f"value {text!r} is legacy", replacement)]
        return [Finding(path, spec.name, "bad-enum", fspec.name,
                        f"value {text!r} not in {list(fspec.values)}")]
    if datatype == "link":
        return _check_link(path, spec, fspec, item, link_index)
    if datatype == "text":
        # YAML loads unquoted ISO dates as date objects; in a text field they are
        # still text the author wrote (e.g. `title: 2026-05-11`).
        ok = isinstance(item, (str, int, float, datetime.date)) and not isinstance(item, bool)
    elif datatype == "date":
        ok = isinstance(item, datetime.date) or (isinstance(item, str) and bool(ISO_DATE.match(item)))
    elif datatype == "bool":
        ok = isinstance(item, bool)
    elif datatype == "number":
        ok = isinstance(item, (int, float)) and not isinstance(item, bool)
    else:  # map
        ok = isinstance(item, dict)
    if ok:
        return []
    return [Finding(path, spec.name, "bad-datatype", fspec.name,
                    f"expected {datatype}, got {type(item).__name__}: {item!r}")]


def _check_link(path, spec, fspec, item, link_index):
    targets = extract_links(item) if isinstance(item, str) else []
    if not targets:
        return [Finding(path, spec.name, "bad-datatype", fspec.name,
                        f"expected a [[wikilink]], got {item!r}")]
    out = []
    for target in targets:
        hits = link_index.lookup(target)
        if not hits:
            out.append(Finding(path, spec.name, "link-dangling", fspec.name,
                               f"[[{target}]] resolves to no file"))
        elif len(hits) > 1:
            out.append(Finding(path, spec.name, "ambiguous-link", fspec.name,
                               f"[[{target}]] matches " + ", ".join(sorted(h[0] for h in hits))))
        elif hits[0][1] not in fspec.to:
            rel, target_type = hits[0]
            out.append(Finding(path, spec.name, "link-wrong-type", fspec.name,
                               f"[[{target}]] is {target_type or 'not a registered note'} ({rel});"
                               f" expected {list(fspec.to)}"))
    return out
