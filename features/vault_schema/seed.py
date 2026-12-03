"""Draft a registry from what a vault already contains. Pure: data in, dict out."""
import datetime
from collections import defaultdict

from features.vault_schema.frontmatter import extract_links
from features.vault_schema.linkindex import LinkIndex
from features.vault_schema.validate import ISO_DATE


def _raw_type(note):
    if note.fm is not None and note.fm.get("type") is not None:
        return str(note.fm["type"])
    return None


def _all(items, predicate):
    return bool(items) and all(predicate(i) for i in items)


def _infer_field(fname, values, index):
    items, spec = [], {}
    for v in values:
        if isinstance(v, list):
            spec["list"] = True
            items.extend(i for i in v if i is not None)
        elif v is not None:
            items.append(v)
    if _all(items, lambda i: isinstance(i, str) and extract_links(i)):
        targets = set()
        for item in items:
            for target in extract_links(item):
                hits = index.lookup(target)
                if len(hits) == 1 and hits[0][1] is not None:
                    targets.add(hits[0][1])
        if targets:
            spec.update(type="link", to=sorted(targets))
            return spec
    elif _all(items, lambda i: isinstance(i, datetime.date)
              or (isinstance(i, str) and ISO_DATE.match(i))):
        spec["type"] = "date"
        return spec
    elif _all(items, lambda i: isinstance(i, bool)):
        spec["type"] = "bool"
        return spec
    elif _all(items, lambda i: isinstance(i, (int, float)) and not isinstance(i, bool)):
        spec["type"] = "number"
        return spec
    elif _all(items, lambda i: isinstance(i, dict)):
        spec["type"] = "map"
        return spec
    elif fname == "status" and items:
        spec.update(type="enum", values=sorted({str(i) for i in items}))
        return spec
    spec["type"] = "text"
    return spec


def draft_registry(notes, others, exclude=()):
    by_type = defaultdict(list)
    for note in notes:
        raw = _raw_type(note)
        if raw is not None:
            by_type[raw].append(note)
    index = LinkIndex([(n.path, _raw_type(n)) for n in notes] + [(o, None) for o in others])
    types = {}
    for tname in sorted(by_type):
        group = by_type[tname]
        fields = {}
        for fname in sorted({k for n in group for k in n.fm if k != "type"}):
            spec = _infer_field(fname, [n.fm.get(fname) for n in group], index)
            if all(n.fm.get(fname) is not None for n in group):
                spec["required"] = True
            fields[fname] = {k: spec[k] for k in ("type", "values", "to", "list", "required") if k in spec}
        types[tname] = {"family": "unassigned", "fields": fields}
    return {
        "schema_version": 1,
        "exclude": list(exclude),
        "families": {"unassigned": {"description": "Drafted by `vault-schema seed`; assign a family"}},
        "field_groups": {},
        "types": types,
    }
