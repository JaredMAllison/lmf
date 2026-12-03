# Vault Schema (core) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build the `vault-schema` LMF feature's core (registry loader, resolver, validator, census, renderers, CLI, seed drafter) and a curated, acceptance-tested Marlin registry, without touching the live vault.

**Architecture:** A plain YAML registry (`vault-schema.yaml`) declares families, field groups and note types. Pure functions resolve a note to a type and validate it; one I/O module walks a vault. A CLI (`vault-schema`) is the single interface for people and skills: JSON by default, text on request.

**Tech Stack:** Python 3.12, PyYAML 6 (already installed), pytest 9. No other dependencies.

**Spec:** `specs/005-vault-schema/spec.md` (branch `005-vault-schema`, this worktree).

**Scope of this plan:** spec rollout step 1 (core + Marlin seed), plus the `render docs` / `render map` commands from step 2. **Not in this plan** (follow-up plan B): how the CLI is deployed for skills to call, installing the registry into the live vault, replacing Marlin's hand-written `schemas.md` (an operator-reviewed vault write), capture/enrich integration (FR-016 to FR-020), the `idea` type (US6, SC-006), and SC-004.

## Global Constraints

- Python 3.12 standard library plus PyYAML only.
- Package directory is `features/vault_schema/` (underscore: Python import names cannot contain hyphens; the spec's `features/vault-schema/` names the feature, not the import path). The CLI name is `vault-schema`.
- All commands run from the LMF worktree root: `cd ~/git/lmf/.worktrees/vault-schema`. Tests: `python3 -m pytest features/vault_schema/tests -q`.
- Import style follows `features/feature_manager`: absolute imports (`from features.vault_schema.registry import ...`), no `__init__.py` files (namespace packages).
- **No test or development step reads or writes the live Marlin vault** (`~/Documents/Obsidian/Marlin`). Acceptance runs against `git archive b3e30f6` of the vault extracted to a scratch directory; that commit is the one the 2026-09-26 audit measured.
- FR-012: the validator is a pure function with no I/O. FR-015: the CLI never modifies a note. FR-014: `render docs` writes a file only when `--out` is given.
- FR-013 exit codes: 0 = no findings above informational; 1 = invalid findings; 2 = registry or usage error.
- Finding kinds, exactly: `parse-error`, `unregistered-type`, `missing-required`, `bad-enum`, `bad-datatype`, `link-wrong-type`, `link-dangling`, `ambiguous-link`, `legacy`, `unknown-field`. Informational = `legacy`, `unknown-field`; all others are invalid.
- Commit messages end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

**Spec deviations, recorded in Task 11:** registry gains a top-level `exclude:` list (vault-specific directories such as `Private`); datatypes gain `map` (memory files' nested `metadata:`); `match:` supports fixed-type path globs only (the `type_at` variant is not needed by any current file).

## Review Focus

1. **Duplicate keys in the registry.** PyYAML silently keeps the last duplicate; a type declared twice must be a registry error, not a quiet overwrite. Test in Task 2.
2. **CRLF line endings and a UTF-8 BOM** (files from Windows or Obsidian mobile). Frontmatter must still parse. Test in Task 1.
3. **An empty frontmatter block** (`---` immediately followed by `---`). It is an empty mapping, not a parse error. Test in Task 1.
4. **Link syntax variants:** `[[Note|alias]]`, `[[Note#Heading]]`, `![[embed.png]]`, `[[Folder/Note]]`, `[[note.md]]`, and case differences must all resolve like Obsidian does. Test in Task 4.
5. **Missing registry file.** Skills rely on a clean exit 2 with a message on stderr to fall back to inbox-only capture. Test in Task 8.

---

### Task 1: Frontmatter parsing

**Files:**
- Create: `features/vault_schema/frontmatter.py`
- Test: `features/vault_schema/tests/test_frontmatter.py`

**Interfaces:**
- Produces: `parse_frontmatter(text: str) -> tuple[dict | None, str | None]` (mapping or None when absent/broken; error string or None). `extract_links(value) -> list[str]` (wikilink targets from a str or nested list; heading and alias stripped). `WIKILINK` compiled regex.

- [ ] **Step 1: Write the failing tests**

```python
# features/vault_schema/tests/test_frontmatter.py
import datetime
from features.vault_schema.frontmatter import parse_frontmatter, extract_links


def test_parses_mapping():
    fm, err = parse_frontmatter("---\ntype: task\ncreated: 2026-01-01\n---\nbody\n")
    assert err is None
    assert fm == {"type": "task", "created": datetime.date(2026, 1, 1)}


def test_no_frontmatter_is_none_without_error():
    assert parse_frontmatter("# Just a heading\n") == (None, None)


def test_empty_block_is_empty_mapping():
    # Review focus 3: '---' directly followed by '---'
    assert parse_frontmatter("---\n---\nbody\n") == ({}, None)


def test_crlf_and_bom_are_tolerated():
    # Review focus 2
    fm, err = parse_frontmatter("﻿---\r\ntype: task\r\n---\r\nbody\r\n")
    assert err is None
    assert fm == {"type": "task"}


def test_unterminated_block_is_error():
    fm, err = parse_frontmatter("---\ntype: task\nno closing fence\n")
    assert fm is None
    assert err == "unterminated frontmatter"


def test_yaml_error_is_reported_not_raised():
    fm, err = parse_frontmatter("---\ntitle: [unclosed\n---\n")
    assert fm is None
    assert err.startswith("yaml error:")


def test_non_mapping_is_error():
    fm, err = parse_frontmatter("---\n- a\n- b\n---\n")
    assert fm is None
    assert err == "frontmatter not a mapping"


def test_keys_are_strings():
    fm, _ = parse_frontmatter("---\n2026: year\n---\n")
    assert fm == {"2026": "year"}


def test_extract_links_strips_heading_and_alias():
    assert extract_links("see [[Note#Part|shown]] and [[Other]]") == ["Note", "Other"]


def test_extract_links_walks_lists_and_embeds():
    assert extract_links(["[[a]]", ["![[pic.png]]"], 3, None]) == ["a", "pic.png"]


def test_extract_links_non_string_is_empty():
    assert extract_links(42) == []
```

- [ ] **Step 2: Run them to verify they fail**

Run: `python3 -m pytest features/vault_schema/tests/test_frontmatter.py -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'features.vault_schema.frontmatter'`

- [ ] **Step 3: Implement**

```python
# features/vault_schema/frontmatter.py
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
    except yaml.YAMLError as exc:
        return None, "yaml error: " + str(exc).splitlines()[0]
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
```

- [ ] **Step 4: Run them to verify they pass**

Run: `python3 -m pytest features/vault_schema/tests/test_frontmatter.py -q`
Expected: `11 passed`

- [ ] **Step 5: Commit**

```bash
git add features/vault_schema/frontmatter.py features/vault_schema/tests/test_frontmatter.py
git commit -m "feat(vault-schema): frontmatter and wikilink parsing

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 2: Registry model, loader and self-validation

**Files:**
- Create: `features/vault_schema/registry.py`
- Test: `features/vault_schema/tests/test_registry.py`

**Interfaces:**
- Produces:
  - `class RegistryError(Exception)`
  - `@dataclass FieldSpec(name: str, datatype: str, required: bool = False, values: tuple = (), to: tuple = (), is_list: bool = False, meaning: str | None = None)`
  - `@dataclass TypeSpec(name: str, family: str, folder: str | None, fields: dict[str, FieldSpec], legacy_fields: dict[str, str], legacy_values: dict[str, dict[str, str]], legacy_names: tuple, match: tuple)`
  - `@dataclass Registry(version: int, families: dict[str, str], types: dict[str, TypeSpec], exclude: tuple)` with method `legacy_name_map() -> dict[str, str]` (old type name → canonical type name)
  - `DATATYPES = {"text", "date", "enum", "link", "bool", "number", "map"}`
  - `parse_registry(data: dict) -> Registry`, `load_registry(path) -> Registry`

- [ ] **Step 1: Write the failing tests**

```python
# features/vault_schema/tests/test_registry.py
import pytest
from features.vault_schema.registry import (
    RegistryError, load_registry, parse_registry,
)

BASE = {
    "schema_version": 1,
    "exclude": ["Private"],
    "families": {"work": {"description": "Things to do"}},
    "field_groups": {"provenance": {"author": {"type": "text"}}},
    "types": {
        "task": {
            "family": "work",
            "folder": "Tasks/",
            "groups": ["provenance"],
            "fields": {
                "status": {"type": "enum", "values": ["queued", "done"], "required": True},
                "project": {"type": "link", "to": ["project"]},
                "tags": {"type": "text", "list": True},
            },
            "legacy": {
                "fields": {"date": "created"},
                "values": {"status": {"deferred": "queued + available_from"}},
            },
        },
        "project": {"family": "work", "legacy": {"names": ["proj"]}},
    },
}


def copy_base():
    import copy
    return copy.deepcopy(BASE)


def test_parses_types_groups_and_legacy():
    reg = parse_registry(copy_base())
    task = reg.types["task"]
    assert reg.exclude == ("Private",)
    assert set(task.fields) == {"author", "status", "project", "tags"}
    assert task.fields["status"].required is True
    assert task.fields["status"].values == ("queued", "done")
    assert task.fields["project"].to == ("project",)
    assert task.fields["tags"].is_list is True
    assert task.legacy_fields == {"date": "created"}
    assert task.legacy_values == {"status": {"deferred": "queued + available_from"}}
    assert reg.legacy_name_map() == {"proj": "project"}


def test_link_to_undeclared_type_fails():
    data = copy_base()
    data["types"]["task"]["fields"]["project"]["to"] = ["ghost"]
    with pytest.raises(RegistryError, match="undeclared type 'ghost'"):
        parse_registry(data)


def test_unknown_group_fails():
    data = copy_base()
    data["types"]["task"]["groups"] = ["nope"]
    with pytest.raises(RegistryError, match="unknown field group 'nope'"):
        parse_registry(data)


def test_empty_enum_fails():
    data = copy_base()
    data["types"]["task"]["fields"]["status"]["values"] = []
    with pytest.raises(RegistryError, match="has no values"):
        parse_registry(data)


def test_unknown_family_fails():
    data = copy_base()
    data["types"]["project"]["family"] = "nope"
    with pytest.raises(RegistryError, match="unknown family"):
        parse_registry(data)


def test_unknown_datatype_fails():
    data = copy_base()
    data["types"]["task"]["fields"]["tags"]["type"] = "string"
    with pytest.raises(RegistryError, match="unknown datatype"):
        parse_registry(data)


def test_field_in_group_and_type_fails():
    data = copy_base()
    data["types"]["task"]["fields"]["author"] = {"type": "text"}
    with pytest.raises(RegistryError, match="declared twice"):
        parse_registry(data)


def test_legacy_name_that_is_a_type_fails():
    data = copy_base()
    data["types"]["project"]["legacy"]["names"] = ["task"]
    with pytest.raises(RegistryError, match="also a declared type"):
        parse_registry(data)


def test_wrong_schema_version_fails():
    data = copy_base()
    data["schema_version"] = 2
    with pytest.raises(RegistryError, match="schema_version"):
        parse_registry(data)


def test_duplicate_yaml_key_fails(tmp_path):
    # Review focus 1: PyYAML would silently keep the second 'task'.
    p = tmp_path / "vault-schema.yaml"
    p.write_text(
        "schema_version: 1\n"
        "families: {work: {description: x}}\n"
        "types:\n"
        "  task: {family: work}\n"
        "  task: {family: work}\n"
    )
    with pytest.raises(RegistryError, match="duplicate key 'task'"):
        load_registry(p)


def test_missing_file_fails(tmp_path):
    with pytest.raises(RegistryError, match="registry not found"):
        load_registry(tmp_path / "absent.yaml")


def test_invalid_yaml_fails(tmp_path):
    p = tmp_path / "vault-schema.yaml"
    p.write_text("types: [unclosed\n")
    with pytest.raises(RegistryError, match="cannot parse"):
        load_registry(p)
```

- [ ] **Step 2: Run them to verify they fail**

Run: `python3 -m pytest features/vault_schema/tests/test_registry.py -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'features.vault_schema.registry'`

- [ ] **Step 3: Implement**

```python
# features/vault_schema/registry.py
"""Load and self-validate a vault-schema.yaml registry."""
from dataclasses import dataclass
from pathlib import Path

import yaml

DATATYPES = {"text", "date", "enum", "link", "bool", "number", "map"}


class RegistryError(Exception):
    """The registry file is missing, unparseable, or internally inconsistent."""


@dataclass
class FieldSpec:
    name: str
    datatype: str
    required: bool = False
    values: tuple = ()
    to: tuple = ()
    is_list: bool = False
    meaning: str | None = None


@dataclass
class TypeSpec:
    name: str
    family: str
    folder: str | None
    fields: dict
    legacy_fields: dict
    legacy_values: dict
    legacy_names: tuple
    match: tuple


@dataclass
class Registry:
    version: int
    families: dict
    types: dict
    exclude: tuple

    def legacy_name_map(self):
        return {old: t.name for t in self.types.values() for old in t.legacy_names}


class _UniqueKeyLoader(yaml.SafeLoader):
    """SafeLoader that rejects duplicate mapping keys instead of keeping the last."""


def _construct_unique_mapping(loader, node, deep=False):
    seen = set()
    for key_node, _ in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if key in seen:
            raise RegistryError(f"duplicate key {key!r} at line {key_node.start_mark.line + 1}")
        seen.add(key)
    return loader.construct_mapping(node, deep=deep)


_UniqueKeyLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _construct_unique_mapping
)


def load_registry(path):
    path = Path(path)
    if not path.is_file():
        raise RegistryError(f"registry not found: {path}")
    try:
        data = yaml.load(path.read_text(encoding="utf-8"), Loader=_UniqueKeyLoader)
    except yaml.YAMLError as exc:
        raise RegistryError(f"cannot parse {path}: {str(exc).splitlines()[0]}") from exc
    return parse_registry(data)


def _parse_fields(owner, raw):
    out = {}
    for fname, spec in (raw or {}).items():
        spec = spec or {}
        datatype = spec.get("type")
        if datatype not in DATATYPES:
            raise RegistryError(f"{owner}: field {fname!r} has unknown datatype {datatype!r}")
        values = tuple(str(v) for v in (spec.get("values") or ()))
        if datatype == "enum" and not values:
            raise RegistryError(f"{owner}: enum field {fname!r} has no values")
        to = spec.get("to") or ()
        if isinstance(to, str):
            to = (to,)
        if datatype == "link" and not to:
            raise RegistryError(f"{owner}: link field {fname!r} has no 'to' types")
        out[str(fname)] = FieldSpec(
            name=str(fname),
            datatype=datatype,
            required=bool(spec.get("required", False)),
            values=values,
            to=tuple(to),
            is_list=bool(spec.get("list", False)),
            meaning=spec.get("meaning"),
        )
    return out


def parse_registry(data):
    if not isinstance(data, dict):
        raise RegistryError("registry must be a mapping")
    version = data.get("schema_version")
    if version != 1:
        raise RegistryError(f"unsupported schema_version: {version!r}")
    families = {
        str(name): (spec or {}).get("description", "")
        for name, spec in (data.get("families") or {}).items()
    }
    groups = {
        str(g): _parse_fields(f"group {g}", fields)
        for g, fields in (data.get("field_groups") or {}).items()
    }
    types = {}
    for tname, traw in (data.get("types") or {}).items():
        tname, traw = str(tname), (traw or {})
        family = traw.get("family")
        if family not in families:
            raise RegistryError(f"type {tname}: unknown family {family!r}")
        fields = {}
        for group in traw.get("groups") or ():
            if group not in groups:
                raise RegistryError(f"type {tname}: unknown field group {group!r}")
            for fname, fspec in groups[group].items():
                if fname in fields:
                    raise RegistryError(f"type {tname}: field {fname!r} declared twice")
                fields[fname] = fspec
        for fname, fspec in _parse_fields(f"type {tname}", traw.get("fields")).items():
            if fname in fields:
                raise RegistryError(f"type {tname}: field {fname!r} declared twice")
            fields[fname] = fspec
        legacy = traw.get("legacy") or {}
        types[tname] = TypeSpec(
            name=tname,
            family=family,
            folder=traw.get("folder"),
            fields=fields,
            legacy_fields={str(k): str(v) for k, v in (legacy.get("fields") or {}).items()},
            legacy_values={
                str(f): {str(k): str(v) for k, v in (m or {}).items()}
                for f, m in (legacy.get("values") or {}).items()
            },
            legacy_names=tuple(str(n) for n in (legacy.get("names") or ())),
            match=tuple(str(p) for p in (traw.get("match") or ())),
        )
    claimed = {}
    for t in types.values():
        for f in t.fields.values():
            for target in f.to:
                if target not in types:
                    raise RegistryError(
                        f"type {t.name}: field {f.name!r} links to undeclared type {target!r}"
                    )
        for old in t.legacy_names:
            if old in types:
                raise RegistryError(f"type {t.name}: legacy name {old!r} is also a declared type")
            if old in claimed:
                raise RegistryError(f"legacy name {old!r} claimed by {claimed[old]} and {t.name}")
            claimed[old] = t.name
    return Registry(
        version=version,
        families=families,
        types=types,
        exclude=tuple(str(e) for e in (data.get("exclude") or ())),
    )
```

- [ ] **Step 4: Run them to verify they pass**

Run: `python3 -m pytest features/vault_schema/tests/test_registry.py -q`
Expected: `12 passed`

- [ ] **Step 5: Commit**

```bash
git add features/vault_schema/registry.py features/vault_schema/tests/test_registry.py
git commit -m "feat(vault-schema): registry loader with self-validation

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 3: Type resolution

**Files:**
- Create: `features/vault_schema/resolve.py`
- Test: `features/vault_schema/tests/test_resolve.py`

**Interfaces:**
- Consumes: `Registry`, `parse_registry` (Task 2).
- Produces: `@dataclass(frozen=True) Resolution(type_name: str | None, source: str, raw: str | None)` where `source` is one of `"match" | "field" | "legacy" | "unregistered"`; `resolve_type(registry, rel_path: str, fm: dict | None) -> Resolution`. Match globs use `fnmatch.fnmatchcase`, where `*` also crosses `/`.

- [ ] **Step 1: Write the failing tests**

```python
# features/vault_schema/tests/test_resolve.py
from features.vault_schema.registry import parse_registry
from features.vault_schema.resolve import resolve_type

REG = parse_registry({
    "schema_version": 1,
    "families": {"work": {}, "system": {}},
    "types": {
        "memory": {"family": "system", "match": ["System/Memory/*"]},
        "task": {"family": "work"},
        "image": {"family": "work", "legacy": {"names": ["image-stub"]}},
    },
})


def test_match_rule_wins_over_type_field():
    r = resolve_type(REG, "System/Memory/x.md", {"type": "project"})
    assert (r.type_name, r.source, r.raw) == ("memory", "match", "project")


def test_match_glob_crosses_directories():
    r = resolve_type(REG, "System/Memory/deep/x.md", None)
    assert (r.type_name, r.source) == ("memory", "match")


def test_type_field():
    r = resolve_type(REG, "Tasks/a.md", {"type": "task"})
    assert (r.type_name, r.source, r.raw) == ("task", "field", "task")


def test_legacy_type_name():
    r = resolve_type(REG, "Images/a.md", {"type": "image-stub"})
    assert (r.type_name, r.source, r.raw) == ("image", "legacy", "image-stub")


def test_unregistered_type():
    r = resolve_type(REG, "Misc/a.md", {"type": "widget"})
    assert (r.type_name, r.source, r.raw) == (None, "unregistered", "widget")


def test_no_frontmatter_and_no_type():
    assert resolve_type(REG, "Misc/a.md", None).source == "unregistered"
    r = resolve_type(REG, "Misc/b.md", {"title": "x"})
    assert (r.type_name, r.raw) == (None, None)


def test_non_string_type_is_stringified():
    r = resolve_type(REG, "Misc/a.md", {"type": 7})
    assert r.raw == "7"
```

- [ ] **Step 2: Run them to verify they fail**

Run: `python3 -m pytest features/vault_schema/tests/test_resolve.py -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'features.vault_schema.resolve'`

- [ ] **Step 3: Implement**

```python
# features/vault_schema/resolve.py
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
```

- [ ] **Step 4: Run them to verify they pass**

Run: `python3 -m pytest features/vault_schema/tests/test_resolve.py -q`
Expected: `7 passed`

- [ ] **Step 5: Commit**

```bash
git add features/vault_schema/resolve.py features/vault_schema/tests/test_resolve.py
git commit -m "feat(vault-schema): type resolution (match, field, legacy)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 4: Link index

**Files:**
- Create: `features/vault_schema/linkindex.py`
- Test: `features/vault_schema/tests/test_linkindex.py`

**Interfaces:**
- Produces: `class LinkIndex(entries: iterable of (rel_path: str, type_name: str | None))` with `lookup(target: str) -> list[tuple[str, str | None]]`: `[]` = dangling, one entry = resolved, more than one = ambiguous. Non-markdown files are indexed by full filename with `type_name=None`.

- [ ] **Step 1: Write the failing tests**

```python
# features/vault_schema/tests/test_linkindex.py
from features.vault_schema.linkindex import LinkIndex
from features.vault_schema.frontmatter import extract_links

IDX = LinkIndex([
    ("Projects/Alpha.md", "project"),
    ("Projects/dup.md", "project"),
    ("Thinking/dup.md", "thinking"),
    ("Root.md", "note"),
    ("Images/pic.png", None),
])


def test_stem_lookup_is_case_insensitive():
    assert IDX.lookup("alpha") == [("Projects/Alpha.md", "project")]


def test_path_lookup_disambiguates():
    assert IDX.lookup("Thinking/dup") == [("Thinking/dup.md", "thinking")]


def test_ambiguous_stem_returns_all():
    assert sorted(IDX.lookup("dup")) == [("Projects/dup.md", "project"), ("Thinking/dup.md", "thinking")]


def test_md_suffix_is_accepted():
    assert IDX.lookup("Root.md") == [("Root.md", "note")]


def test_non_markdown_file_resolves_by_full_name():
    assert IDX.lookup("pic.png") == [("Images/pic.png", None)]


def test_dangling():
    assert IDX.lookup("nowhere") == []


def test_link_syntax_variants_resolve():
    # Review focus 4: alias, heading, embed, folder path, case
    text = "[[Alpha|A]] [[alpha#Part]] ![[pic.png]] [[Projects/Alpha]] [[ALPHA]]"
    resolved = [IDX.lookup(t) for t in extract_links(text)]
    assert resolved == [
        [("Projects/Alpha.md", "project")],
        [("Projects/Alpha.md", "project")],
        [("Images/pic.png", None)],
        [("Projects/Alpha.md", "project")],
        [("Projects/Alpha.md", "project")],
    ]
```

- [ ] **Step 2: Run them to verify they fail**

Run: `python3 -m pytest features/vault_schema/tests/test_linkindex.py -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'features.vault_schema.linkindex'`

- [ ] **Step 3: Implement**

```python
# features/vault_schema/linkindex.py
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
```

- [ ] **Step 4: Run them to verify they pass**

Run: `python3 -m pytest features/vault_schema/tests/test_linkindex.py -q`
Expected: `7 passed`

- [ ] **Step 5: Commit**

```bash
git add features/vault_schema/linkindex.py features/vault_schema/tests/test_linkindex.py
git commit -m "feat(vault-schema): Obsidian-style link index

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 5: Validator

**Files:**
- Create: `features/vault_schema/validate.py`
- Test: `features/vault_schema/tests/test_validate.py`

**Interfaces:**
- Consumes: `parse_registry`, `FieldSpec`, `TypeSpec` (Task 2); `Resolution`, `resolve_type` (Task 3); `LinkIndex` (Task 4); `extract_links` (Task 1).
- Produces: `INFORMATIONAL = frozenset({"legacy", "unknown-field"})`; `@dataclass(frozen=True) Finding(path: str, type: str | None, kind: str, field: str | None, detail: str, suggested_fix: str | None = None)` with property `informational -> bool` and `to_dict() -> dict`; `validate_note(registry, rel_path, fm, parse_error, resolution, link_index) -> list[Finding]`.
- Datatype rules: `text` = str/int/float (not bool); `date` = `datetime.date` or `YYYY-MM-DD` string; `bool`; `number` = int/float (not bool); `map` = dict; `enum` = `str(value)` in values, else legacy value → `legacy`, else `bad-enum`; `link` = a string containing at least one wikilink. `None` counts as absent. A scalar in a `list: true` field is accepted as a single item; a list in a single-valued field is `bad-datatype`.

- [ ] **Step 1: Write the failing tests**

```python
# features/vault_schema/tests/test_validate.py
import datetime
from features.vault_schema.registry import parse_registry
from features.vault_schema.resolve import resolve_type
from features.vault_schema.linkindex import LinkIndex
from features.vault_schema.validate import validate_note, INFORMATIONAL

REG = parse_registry({
    "schema_version": 1,
    "families": {"work": {}, "thought": {}, "system": {}},
    "types": {
        "memory": {
            "family": "system", "match": ["System/Memory/*"],
            "fields": {"metadata": {"type": "map"}},
            "legacy": {"fields": {"type": "metadata.type"}},
        },
        "task": {
            "family": "work",
            "fields": {
                "status": {"type": "enum", "values": ["queued", "done"], "required": True},
                "project": {"type": "link", "to": ["project"]},
                "created": {"type": "date"},
                "tags": {"type": "text", "list": True},
                "flag": {"type": "bool"},
                "effort": {"type": "number"},
            },
            "legacy": {"values": {"status": {"deferred": "queued + available_from"}},
                       "fields": {"date": "created"}},
        },
        "project": {"family": "work"},
        "thinking": {"family": "thought"},
        "image": {"family": "work", "legacy": {"names": ["image-stub"]}},
    },
})
IDX = LinkIndex([
    ("Projects/alpha.md", "project"), ("Thinking/idea.md", "thinking"),
    ("Projects/dup.md", "project"), ("Thinking/dup.md", "thinking"),
])


def check(path, fm, parse_error=None):
    res = resolve_type(REG, path, fm)
    return [(f.kind, f.field) for f in validate_note(REG, path, fm, parse_error, res, IDX)]


def task(**extra):
    return {"type": "task", "status": "queued", **extra}


def test_clean_task_has_no_findings():
    assert check("Tasks/a.md", task(project="[[alpha]]", created=datetime.date(2026, 1, 1),
                                    tags=["x"], flag=True, effort=2)) == []


def test_parse_error_short_circuits():
    assert check("Misc/a.md", None, parse_error="yaml error: x") == [("parse-error", None)]


def test_unregistered_type():
    assert check("Misc/a.md", {"type": "widget"}) == [("unregistered-type", None)]
    assert check("Misc/b.md", None) == [("unregistered-type", None)]


def test_missing_required():
    assert check("Tasks/a.md", {"type": "task"}) == [("missing-required", "status")]


def test_none_is_absent():
    assert check("Tasks/a.md", task(created=None, project=None)) == []


def test_bad_enum_and_legacy_value():
    assert check("Tasks/a.md", task(status="banana")) == [("bad-enum", "status")]
    assert check("Tasks/a.md", task(status="deferred")) == [("legacy", "status")]


def test_legacy_field_and_legacy_type_name():
    assert check("Tasks/a.md", task(date=datetime.date(2026, 1, 1))) == [("legacy", "date")]
    assert check("Images/a.md", {"type": "image-stub"}) == [("legacy", "type")]


def test_legacy_memory_type_field():
    assert check("System/Memory/m.md", {"type": "project", "metadata": {"type": "x"}}) == [("legacy", "type")]


def test_unknown_field_is_informational():
    assert check("Tasks/a.md", task(colour="red")) == [("unknown-field", "colour")]
    assert "unknown-field" in INFORMATIONAL and "legacy" in INFORMATIONAL


def test_datatypes():
    assert check("Tasks/a.md", task(created="2026-01-01")) == []
    assert check("Tasks/a.md", task(created="soon")) == [("bad-datatype", "created")]
    assert check("Tasks/a.md", task(flag="yes")) == [("bad-datatype", "flag")]
    assert check("Tasks/a.md", task(effort=True)) == [("bad-datatype", "effort")]
    assert check("System/Memory/m.md", {"metadata": "flat"}) == [("bad-datatype", "metadata")]


def test_scalar_accepted_in_list_field_but_list_rejected_in_scalar_field():
    assert check("Tasks/a.md", task(tags="solo")) == []
    assert check("Tasks/a.md", task(created=[datetime.date(2026, 1, 1)])) == [("bad-datatype", "created")]


def test_links():
    assert check("Tasks/a.md", task(project="alpha")) == [("bad-datatype", "project")]
    assert check("Tasks/a.md", task(project="[[nowhere]]")) == [("link-dangling", "project")]
    assert check("Tasks/a.md", task(project="[[idea]]")) == [("link-wrong-type", "project")]
    assert check("Tasks/a.md", task(project="[[dup]]")) == [("ambiguous-link", "project")]
    assert check("Tasks/a.md", task(project="[[Projects/dup]]")) == []


def test_finding_serialises():
    res = resolve_type(REG, "Tasks/a.md", {"type": "task"})
    f = validate_note(REG, "Tasks/a.md", {"type": "task"}, None, res, IDX)[0]
    assert f.to_dict() == {
        "path": "Tasks/a.md", "type": "task", "kind": "missing-required",
        "field": "status", "detail": "required field 'status' is missing", "suggested_fix": None,
    }
    assert f.informational is False
```

- [ ] **Step 2: Run them to verify they fail**

Run: `python3 -m pytest features/vault_schema/tests/test_validate.py -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'features.vault_schema.validate'`

- [ ] **Step 3: Implement**

```python
# features/vault_schema/validate.py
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
        ok = isinstance(item, (str, int, float)) and not isinstance(item, bool)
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
```

- [ ] **Step 4: Run them to verify they pass**

Run: `python3 -m pytest features/vault_schema/tests/test_validate.py -q`
Expected: `13 passed`

- [ ] **Step 5: Commit**

```bash
git add features/vault_schema/validate.py features/vault_schema/tests/test_validate.py
git commit -m "feat(vault-schema): note validator and finding kinds

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 6: Census and the fixture vault

**Files:**
- Create: `features/vault_schema/census.py`
- Create: fixture vault under `features/vault_schema/tests/fixtures/vault/` (files listed in Step 1)
- Test: `features/vault_schema/tests/test_census.py`

**Interfaces:**
- Consumes: Tasks 1 to 5.
- Produces:
  - `@dataclass NoteRecord(path: str, fm: dict | None, parse_error: str | None)`
  - `walk_vault(root, exclude: tuple) -> iterator of (rel_path: str, is_markdown: bool)`: sorted, skips dot-directories, symlinks, and any directory whose name or relative path matches an `exclude` glob.
  - `read_note(root, rel_path) -> NoteRecord`
  - `scan_vault(root, registry) -> (notes: list[NoteRecord], others: list[str], resolutions: dict[str, Resolution], index: LinkIndex)`
  - `@dataclass CensusResult(notes, others, resolutions, findings: list[Finding], raw_type_counts: Counter, type_counts: Counter, link_edges: Counter)`; `link_edges` keys are `(src_type, field, dst_type_or "(unregistered)")`.
  - `run_census(root, registry) -> CensusResult`
  - `FIXTURE_VAULT` is not exported; tests build the path themselves.

- [ ] **Step 1: Create the fixture vault**

Create each file with exactly this content. Paths are relative to `features/vault_schema/tests/fixtures/vault/`.

`vault-schema.yaml`:
```yaml
schema_version: 1
exclude: [Private]
families:
  work: {description: "Things to do"}
  thought: {description: "Ideas at some rigor level"}
  source: {description: "Captured external artifacts"}
  system: {description: "The prosthetic describing itself"}
field_groups:
  provenance:
    author: {type: text, meaning: "who did the write+save"}
types:
  memory:
    family: system
    match: ["System/Memory/*"]
    fields:
      name: {type: text}
      description: {type: text}
      metadata: {type: map}
    legacy:
      fields: {type: metadata.type}
  task:
    family: work
    folder: Tasks/
    groups: [provenance]
    fields:
      status: {type: enum, values: [queued, active, waiting, done, cancelled, mothballed], required: true}
      project: {type: link, to: [project]}
      created: {type: date}
    legacy:
      values:
        status: {deferred: "queued + available_from (ADR-061)"}
  project:
    family: work
    folder: Projects/
    fields:
      status: {type: enum, values: [active, complete, on-hold, evergreen, mothballed], required: true}
  thinking:
    family: thought
    folder: Thinking/
    groups: [provenance]
    fields:
      created: {type: date}
    legacy:
      fields: {date: created}
  image:
    family: source
    folder: Images/
    fields:
      file_path: {type: text}
    legacy:
      names: [image-stub]
```

`Tasks/good-task.md`:
```markdown
---
type: task
status: queued
project: "[[alpha]]"
created: 2026-01-01
---
A clean task.
```

`Tasks/alias-link.md`:
```markdown
---
type: task
status: active
project: "[[Projects/alpha|Alpha]]"
---
```

`Tasks/legacy-status.md`:
```markdown
---
type: task
status: deferred
project: "[[alpha]]"
---
```

`Tasks/bad-enum.md`:
```markdown
---
type: task
status: banana
project: "[[alpha]]"
---
```

`Tasks/missing-required.md`:
```markdown
---
type: task
project: "[[alpha]]"
---
```

`Tasks/unknown-field.md`:
```markdown
---
type: task
status: done
project: "[[alpha]]"
colour: red
---
```

`Tasks/dangling.md`:
```markdown
---
type: task
status: queued
project: "[[nowhere]]"
---
```

`Tasks/wrong-type.md`:
```markdown
---
type: task
status: queued
project: "[[beta-idea]]"
---
```

`Tasks/ambiguous.md`:
```markdown
---
type: task
status: queued
project: "[[dup]]"
---
```

`Projects/alpha.md`:
```markdown
---
type: project
status: active
---
```

`Projects/dup.md`:
```markdown
---
type: project
status: on-hold
---
```

`Thinking/beta-idea.md`:
```markdown
---
type: thinking
author: Jared
date: 2026-01-02
---
```

`Thinking/dup.md`:
```markdown
---
type: thinking
created: 2026-01-03
---
```

`Images/old-stub.md`:
```markdown
---
type: image-stub
file_path: ~/Documents/vault/images/x.png
---
```

`Misc/unknown.md`:
```markdown
---
type: widget
---
```

`Misc/no-frontmatter.md`:
```markdown
# No frontmatter here
```

`Misc/empty-fm.md`:
```markdown
---
---
Empty block.
```

`Misc/broken.md`:
```markdown
---
title: [unclosed
---
```

`System/Memory/mem-old.md`:
```markdown
---
name: old memory
description: legacy flat format
type: project
---
```

`System/Memory/mem-new.md`:
```markdown
---
name: new memory
description: nested format
metadata:
  type: feedback
---
```

`Private/secret.md`:
```markdown
---
type: task
status: queued
---
Excluded by the registry; must never appear in results.
```

`Images/pic.png`: a file containing the single line `not really a png`.

- [ ] **Step 2: Write the failing tests**

```python
# features/vault_schema/tests/test_census.py
from pathlib import Path

from features.vault_schema.census import run_census, walk_vault, read_note
from features.vault_schema.registry import load_registry

FIXTURE = Path(__file__).parent / "fixtures" / "vault"
REG = load_registry(FIXTURE / "vault-schema.yaml")

EXPECTED = {
    ("Tasks/legacy-status.md", "legacy"),
    ("Tasks/bad-enum.md", "bad-enum"),
    ("Tasks/missing-required.md", "missing-required"),
    ("Tasks/unknown-field.md", "unknown-field"),
    ("Tasks/dangling.md", "link-dangling"),
    ("Tasks/wrong-type.md", "link-wrong-type"),
    ("Tasks/ambiguous.md", "ambiguous-link"),
    ("Thinking/beta-idea.md", "legacy"),
    ("Images/old-stub.md", "legacy"),
    ("Misc/unknown.md", "unregistered-type"),
    ("Misc/no-frontmatter.md", "unregistered-type"),
    ("Misc/empty-fm.md", "unregistered-type"),
    ("Misc/broken.md", "parse-error"),
    ("System/Memory/mem-old.md", "legacy"),
}


def test_walk_excludes_private_and_lists_non_markdown():
    files = dict(walk_vault(FIXTURE, REG.exclude))
    assert "Private/secret.md" not in files
    assert files["Images/pic.png"] is False
    assert files["Tasks/good-task.md"] is True


def test_read_note():
    rec = read_note(FIXTURE, "Misc/broken.md")
    assert rec.fm is None and rec.parse_error.startswith("yaml error:")


def test_findings_are_exactly_the_expected_set():
    result = run_census(FIXTURE, REG)
    assert {(f.path, f.kind) for f in result.findings} == EXPECTED


def test_counts():
    result = run_census(FIXTURE, REG)
    assert len(result.notes) == 20
    assert result.others == ["vault-schema.yaml", "Images/pic.png"]
    assert dict(result.raw_type_counts) == {
        "task": 9, "project": 3, "thinking": 2, "image-stub": 1, "widget": 1,
    }
    assert result.type_counts["memory"] == 2
    assert result.type_counts["project"] == 2
    assert result.type_counts["image"] == 1


def test_link_edges():
    result = run_census(FIXTURE, REG)
    assert result.link_edges[("task", "project", "project")] == 6
    assert result.link_edges[("task", "project", "thinking")] == 1


def test_census_is_deterministic():
    a = [f.to_dict() for f in run_census(FIXTURE, REG).findings]
    b = [f.to_dict() for f in run_census(FIXTURE, REG).findings]
    assert a == b
```

- [ ] **Step 3: Run them to verify they fail**

Run: `python3 -m pytest features/vault_schema/tests/test_census.py -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'features.vault_schema.census'`

- [ ] **Step 4: Implement**

```python
# features/vault_schema/census.py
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
    text = (Path(root) / rel_path).read_text(encoding="utf-8", errors="replace")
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
```

- [ ] **Step 5: Run them to verify they pass**

Run: `python3 -m pytest features/vault_schema/tests -q`
Expected: all tests pass (`56 passed`: 11 + 12 + 7 + 7 + 13 + 6)

- [ ] **Step 6: Commit**

```bash
git add features/vault_schema/census.py features/vault_schema/tests/test_census.py features/vault_schema/tests/fixtures
git commit -m "feat(vault-schema): vault census over a fixture vault

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 7: Renderers (generated docs and map)

**Files:**
- Create: `features/vault_schema/render.py`
- Test: `features/vault_schema/tests/test_render.py`

**Interfaces:**
- Consumes: `Registry` (Task 2), `CensusResult` (Task 6).
- Produces: `render_docs(registry, census=None) -> str` (markdown; counts shown only when `census` is given); `render_map(registry, census) -> str` (a fenced Mermaid `flowchart LR` block: one subgraph per family, one node per type labelled `name (count)`, one edge per link field labelled `field (count)` where count sums `link_edges` over the field's `to` types). Both deterministic.

- [ ] **Step 1: Write the failing tests**

```python
# features/vault_schema/tests/test_render.py
from pathlib import Path

from features.vault_schema.census import run_census
from features.vault_schema.registry import load_registry
from features.vault_schema.render import render_docs, render_map

FIXTURE = Path(__file__).parent / "fixtures" / "vault"
REG = load_registry(FIXTURE / "vault-schema.yaml")
CENSUS = run_census(FIXTURE, REG)


def test_docs_header_says_generated():
    docs = render_docs(REG, CENSUS)
    assert docs.startswith("# Vault schema\n")
    assert "Generated by `vault-schema render docs`" in docs
    assert "Do not edit by hand" in docs


def test_docs_list_types_fields_and_legacy():
    docs = render_docs(REG, CENSUS)
    assert "### task" in docs
    assert "Family: work · Folder: `Tasks/` · Notes: 9" in docs
    assert "| `status` | enum | yes | queued, active, waiting, done, cancelled, mothballed |  |" in docs
    assert "| `project` | link | no | → project |  |" in docs
    assert "| `author` | text | no |  | who did the write+save |" in docs
    assert "- value `deferred` in `status` → queued + available_from (ADR-061)" in docs
    assert "- type name `image-stub` → `image`" in docs
    assert "- path `System/Memory/*`" in docs


def test_docs_without_census_omit_counts():
    assert "Notes:" not in render_docs(REG)


def test_docs_are_deterministic():
    assert render_docs(REG, CENSUS) == render_docs(REG, CENSUS)


def test_map_nodes_edges_and_families():
    m = render_map(REG, CENSUS)
    assert m.startswith("```mermaid\nflowchart LR\n")
    assert m.endswith("```\n")
    assert '  subgraph fam_work ["work"]' in m
    assert '    task["task (9)"]' in m
    assert '  task -- "project (6)" --> project' in m
    assert render_map(REG, CENSUS) == m


def test_map_sanitises_ids():
    from features.vault_schema.registry import parse_registry
    reg = parse_registry({
        "schema_version": 1, "families": {"work": {}},
        "types": {"project-changelog": {"family": "work"}},
    })
    assert 'project_changelog["project-changelog (0)"]' in render_map(reg, CENSUS)
```

- [ ] **Step 2: Run them to verify they fail**

Run: `python3 -m pytest features/vault_schema/tests/test_render.py -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'features.vault_schema.render'`

- [ ] **Step 3: Implement**

```python
# features/vault_schema/render.py
"""Generate human views of the registry. Pure: returns text, writes nothing."""
import re


def _node_id(name):
    return re.sub(r"[^A-Za-z0-9_]", "_", name)


def _constraint(fspec):
    if fspec.datatype == "enum":
        return ", ".join(fspec.values)
    if fspec.datatype == "link":
        return "→ " + ", ".join(fspec.to)
    return ""


def render_docs(registry, census=None):
    lines = [
        "# Vault schema",
        "",
        "> Generated by `vault-schema render docs` from `vault-schema.yaml`. "
        "**Do not edit by hand**: edit the registry and re-render.",
        "",
        "## Families",
        "",
        "| Family | Description | Types |",
        "|---|---|---|",
    ]
    for fam, desc in registry.families.items():
        members = ", ".join(t.name for t in registry.types.values() if t.family == fam)
        lines.append(f"| {fam} | {desc} | {members} |")
    lines += ["", "## Types", ""]
    for t in registry.types.values():
        meta = [f"Family: {t.family}"]
        if t.folder:
            meta.append(f"Folder: `{t.folder}`")
        if census is not None:
            meta.append(f"Notes: {census.type_counts.get(t.name, 0)}")
        lines += [f"### {t.name}", "", " · ".join(meta), ""]
        if t.match:
            lines += ["Matched by:"] + [f"- path `{p}`" for p in t.match] + [""]
        if t.fields:
            lines += [
                "| Field | Datatype | Required | Values / links to | Meaning |",
                "|---|---|---|---|---|",
            ]
            for f in t.fields.values():
                datatype = f.datatype + (" (list)" if f.is_list else "")
                required = "yes" if f.required else "no"
                lines.append(f"| `{f.name}` | {datatype} | {required} | {_constraint(f)} | {f.meaning or ''} |")
            lines.append("")
        legacy = (
            [f"- type name `{n}` → `{t.name}`" for n in t.legacy_names]
            + [f"- field `{old}` → `{new}`" for old, new in t.legacy_fields.items()]
            + [f"- value `{v}` in `{field}` → {repl}"
               for field, vals in t.legacy_values.items() for v, repl in vals.items()]
        )
        if legacy:
            lines += ["Legacy (recognised, flagged as informational):"] + legacy + [""]
    return "\n".join(lines).rstrip("\n") + "\n"


def render_map(registry, census):
    lines = ["```mermaid", "flowchart LR"]
    for fam in registry.families:
        members = [t for t in registry.types.values() if t.family == fam]
        if not members:
            continue
        lines.append(f'  subgraph fam_{_node_id(fam)} ["{fam}"]')
        for t in members:
            lines.append(f'    {_node_id(t.name)}["{t.name} ({census.type_counts.get(t.name, 0)})"]')
        lines.append("  end")
    for t in registry.types.values():
        for f in t.fields.values():
            if f.datatype != "link":
                continue
            for dst in f.to:
                count = census.link_edges.get((t.name, f.name, dst), 0)
                lines.append(f'  {_node_id(t.name)} -- "{f.name} ({count})" --> {_node_id(dst)}')
    lines.append("```")
    return "\n".join(lines) + "\n"
```

Note: `render_map` draws one edge per `to` type, so a field linking to two types draws two edges, each with its own count.

- [ ] **Step 4: Run them to verify they pass**

Run: `python3 -m pytest features/vault_schema/tests/test_render.py -q`
Expected: `6 passed`

- [ ] **Step 5: Commit**

```bash
git add features/vault_schema/render.py features/vault_schema/tests/test_render.py
git commit -m "feat(vault-schema): generated docs and Mermaid map

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 8: CLI and launcher

**Files:**
- Create: `features/vault_schema/cli.py`
- Create: `scripts/vault-schema` (executable)
- Test: `features/vault_schema/tests/test_cli.py`

**Interfaces:**
- Consumes: Tasks 2 to 7.
- Produces: `main(argv: list[str] | None = None) -> int`. Subcommands (each accepts `--vault PATH` default `.`, `--registry PATH` default `<vault>/vault-schema.yaml`, `--text`):
  - `validate FILE|- [--as REL_PATH]` → JSON list of findings.
  - `drift` → JSON `{"notes": int, "other_files": int, "raw_types": {name: count}, "summary": {kind: count}, "findings": [...]}`; `raw_types` sorted by count descending then name.
  - `render docs [--out PATH]`, `render map`.
  - `seed [--exclude GLOB ...]` is added in Task 9.
- Errors go to stderr prefixed `vault-schema: `; exit codes per FR-013.

- [ ] **Step 1: Write the failing tests**

```python
# features/vault_schema/tests/test_cli.py
import json
import os
import subprocess
import sys
from pathlib import Path

from features.vault_schema.cli import main

FIXTURE = Path(__file__).parent / "fixtures" / "vault"
LMF_ROOT = Path(__file__).resolve().parents[3]


def run(argv, capsys, stdin=None, monkeypatch=None):
    if stdin is not None:
        import io
        monkeypatch.setattr(sys, "stdin", io.StringIO(stdin))
    code = main(argv)
    out, err = capsys.readouterr()
    return code, out, err


def test_validate_clean_file(capsys):
    code, out, _ = run(["validate", str(FIXTURE / "Tasks/good-task.md"), "--vault", str(FIXTURE)], capsys)
    assert code == 0
    assert json.loads(out) == []


def test_validate_invalid_file(capsys):
    code, out, _ = run(["validate", str(FIXTURE / "Tasks/bad-enum.md"), "--vault", str(FIXTURE)], capsys)
    assert code == 1
    assert [f["kind"] for f in json.loads(out)] == ["bad-enum"]


def test_validate_informational_only_exits_zero(capsys):
    code, out, _ = run(["validate", str(FIXTURE / "Tasks/unknown-field.md"), "--vault", str(FIXTURE)], capsys)
    assert code == 0
    assert [f["kind"] for f in json.loads(out)] == ["unknown-field"]


def test_validate_draft_from_stdin(capsys, monkeypatch):
    draft = "---\ntype: task\nstatus: queued\nproject: \"[[nowhere]]\"\n---\n"
    code, out, _ = run(["validate", "-", "--as", "Tasks/new.md", "--vault", str(FIXTURE)],
                       capsys, stdin=draft, monkeypatch=monkeypatch)
    assert code == 1
    assert json.loads(out)[0]["kind"] == "link-dangling"


def test_validate_stdin_requires_as(capsys, monkeypatch):
    code, _, err = run(["validate", "-", "--vault", str(FIXTURE)], capsys, stdin="", monkeypatch=monkeypatch)
    assert code == 2
    assert "--as" in err


def test_missing_registry_exits_2_with_message(capsys, tmp_path):
    # Review focus 5: skills rely on this to fall back to inbox-only capture.
    code, out, err = run(["drift", "--vault", str(tmp_path)], capsys)
    assert code == 2
    assert out == ""
    assert err.startswith("vault-schema: registry error: registry not found:")


def test_drift_json(capsys):
    code, out, _ = run(["drift", "--vault", str(FIXTURE)], capsys)
    data = json.loads(out)
    assert code == 1
    assert data["notes"] == 20
    assert data["other_files"] == 2
    assert list(data["raw_types"].items())[0] == ("task", 9)
    assert data["summary"]["legacy"] == 4
    assert len(data["findings"]) == 14


def test_drift_text(capsys):
    code, out, _ = run(["drift", "--vault", str(FIXTURE), "--text"], capsys)
    assert code == 1
    assert "notes: 20" in out
    assert "legacy: 4" in out


def test_render_docs_to_stdout_and_file(capsys, tmp_path):
    code, out, _ = run(["render", "docs", "--vault", str(FIXTURE)], capsys)
    assert code == 0 and out.startswith("# Vault schema")
    target = tmp_path / "schemas.md"
    code, out, _ = run(["render", "docs", "--vault", str(FIXTURE), "--out", str(target)], capsys)
    assert code == 0 and out == ""
    assert target.read_text().startswith("# Vault schema")


def test_render_map(capsys):
    code, out, _ = run(["render", "map", "--vault", str(FIXTURE)], capsys)
    assert code == 0 and out.startswith("```mermaid")


def test_cli_never_modifies_notes(capsys):
    before = {p: p.read_bytes() for p in FIXTURE.rglob("*") if p.is_file()}
    run(["drift", "--vault", str(FIXTURE)], capsys)
    run(["validate", str(FIXTURE / "Tasks/bad-enum.md"), "--vault", str(FIXTURE)], capsys)
    after = {p: p.read_bytes() for p in FIXTURE.rglob("*") if p.is_file()}
    assert before == after


def test_launcher_runs_from_any_directory(tmp_path):
    proc = subprocess.run(
        [str(LMF_ROOT / "scripts" / "vault-schema"), "drift", "--vault", str(FIXTURE)],
        cwd=tmp_path, capture_output=True, text=True,
    )
    assert proc.returncode == 1
    assert json.loads(proc.stdout)["notes"] == 20
```

- [ ] **Step 2: Run them to verify they fail**

Run: `python3 -m pytest features/vault_schema/tests/test_cli.py -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'features.vault_schema.cli'`

- [ ] **Step 3: Implement the CLI**

```python
# features/vault_schema/cli.py
"""vault-schema command line. The single interface for people and skills."""
import argparse
import json
import sys
from collections import Counter
from pathlib import Path

from features.vault_schema.census import run_census, scan_vault
from features.vault_schema.frontmatter import parse_frontmatter
from features.vault_schema.registry import RegistryError, load_registry
from features.vault_schema.render import render_docs, render_map
from features.vault_schema.resolve import resolve_type
from features.vault_schema.validate import validate_note


class UsageError(Exception):
    pass


def _parser():
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--vault", default=".", help="vault root (default: current directory)")
    common.add_argument("--registry", help="registry file (default: <vault>/vault-schema.yaml)")
    common.add_argument("--text", action="store_true", help="human-readable output instead of JSON")
    parser = argparse.ArgumentParser(prog="vault-schema")
    sub = parser.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("validate", parents=[common], help="validate one note or a draft on stdin")
    v.add_argument("file", help="path to a note, or - for stdin")
    v.add_argument("--as", dest="as_path", help="vault-relative path to validate the note as")
    sub.add_parser("drift", parents=[common], help="validate the whole vault")
    r = sub.add_parser("render", parents=[common], help="generate docs or a Mermaid map")
    r.add_argument("what", choices=["docs", "map"])
    r.add_argument("--out", help="write docs to this file instead of stdout")
    return parser, sub, common


def _exit_code(findings):
    return 1 if any(not f.informational for f in findings) else 0


def _print_findings(findings, as_text):
    if as_text:
        for f in findings:
            fix = f"  (fix: {f.suggested_fix})" if f.suggested_fix else ""
            print(f"{f.path}: {f.kind} {f.field or ''}: {f.detail}{fix}")
    else:
        print(json.dumps([f.to_dict() for f in findings], indent=1, ensure_ascii=False))


def _cmd_validate(args, registry, vault):
    if args.file == "-":
        if not args.as_path:
            raise UsageError("validate - requires --as REL_PATH")
        text, rel = sys.stdin.read(), args.as_path
    else:
        path = Path(args.file).resolve()
        if args.as_path:
            rel = args.as_path
        else:
            try:
                rel = path.relative_to(vault).as_posix()
            except ValueError:
                raise UsageError(f"{path} is outside the vault; pass --as REL_PATH") from None
        text = path.read_text(encoding="utf-8", errors="replace")
    _, _, _, index = scan_vault(vault, registry)
    fm, err = parse_frontmatter(text)
    findings = validate_note(registry, rel, fm, err, resolve_type(registry, rel, fm), index)
    _print_findings(findings, args.text)
    return _exit_code(findings)


def _cmd_drift(args, registry, vault):
    census = run_census(vault, registry)
    summary = Counter(f.kind for f in census.findings)
    raw = sorted(census.raw_type_counts.items(), key=lambda kv: (-kv[1], kv[0]))
    if args.text:
        invalid = sum(1 for f in census.findings if not f.informational)
        print(f"notes: {len(census.notes)}   other files: {len(census.others)}   "
              f"distinct raw types: {len(raw)}")
        print(f"findings: {invalid} invalid, {len(census.findings) - invalid} informational")
        for kind, count in sorted(summary.items()):
            print(f"  {kind}: {count}")
    else:
        print(json.dumps({
            "notes": len(census.notes),
            "other_files": len(census.others),
            "raw_types": dict(raw),
            "summary": dict(sorted(summary.items())),
            "findings": [f.to_dict() for f in census.findings],
        }, indent=1, ensure_ascii=False))
    return _exit_code(census.findings)


def _cmd_render(args, registry, vault):
    census = run_census(vault, registry)
    if args.what == "map":
        sys.stdout.write(render_map(registry, census))
        return 0
    docs = render_docs(registry, census)
    if args.out:
        Path(args.out).write_text(docs, encoding="utf-8")
    else:
        sys.stdout.write(docs)
    return 0


COMMANDS = {"validate": _cmd_validate, "drift": _cmd_drift, "render": _cmd_render}


def main(argv=None):
    parser, _, _ = _parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code or 0)
    vault = Path(args.vault).resolve()
    try:
        if args.cmd in EXTRA_COMMANDS:
            return EXTRA_COMMANDS[args.cmd](args, vault)
        registry = load_registry(args.registry or vault / "vault-schema.yaml")
        return COMMANDS[args.cmd](args, registry, vault)
    except RegistryError as exc:
        print(f"vault-schema: registry error: {exc}", file=sys.stderr)
        return 2
    except UsageError as exc:
        print(f"vault-schema: {exc}", file=sys.stderr)
        return 2


# Commands that do not need a registry (seed, Task 9) register here.
EXTRA_COMMANDS = {}


if __name__ == "__main__":
    sys.exit(main())
```

- [ ] **Step 4: Create the launcher**

```bash
cat > scripts/vault-schema <<'EOF'
#!/usr/bin/env bash
# Launcher for the vault-schema LMF feature. Works from any directory.
LMF_ROOT="$(cd "$(dirname "$(readlink -f "$0")")/.." && pwd)"
PYTHONPATH="$LMF_ROOT${PYTHONPATH:+:$PYTHONPATH}" exec python3 -m features.vault_schema.cli "$@"
EOF
chmod +x scripts/vault-schema
```

- [ ] **Step 5: Run the tests to verify they pass**

Run: `python3 -m pytest features/vault_schema/tests -q`
Expected: all pass (`74 passed`)

- [ ] **Step 6: Commit**

```bash
git add features/vault_schema/cli.py features/vault_schema/tests/test_cli.py scripts/vault-schema
git commit -m "feat(vault-schema): CLI (validate, drift, render) and launcher

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 9: Seed drafter

A registry drafted from what a vault already contains. It is how Marlin's registry is seeded (FR-021), and how any existing vault adopting LMF gets a starting point.

**Files:**
- Create: `features/vault_schema/seed.py`
- Modify: `features/vault_schema/cli.py` (register the `seed` subcommand)
- Test: `features/vault_schema/tests/test_seed.py`

**Interfaces:**
- Consumes: `walk_vault`, `read_note` (Task 6); `LinkIndex` (Task 4); `extract_links` (Task 1); `ISO_DATE` (Task 5); `parse_registry` (Task 2).
- Produces: `draft_registry(notes: list[NoteRecord], others: list[str], exclude: tuple = ()) -> dict` (registry data; every observed raw type in family `unassigned`; each field that appears on the type; `required: true` when non-null on every note of the type; datatype inferred: `link` if every value holds wikilinks and at least one resolves to a typed note, with `to` = the resolved raw types; else `date`, `bool`, `number`, `map` if every value is that; `enum` for `status`; else `text`; `list: true` if any value is a list). CLI `seed [--exclude GLOB ...]` prints the draft as YAML.

- [ ] **Step 1: Write the failing tests**

```python
# features/vault_schema/tests/test_seed.py
import json
import subprocess
from pathlib import Path

import yaml

from features.vault_schema.census import read_note, walk_vault
from features.vault_schema.registry import parse_registry
from features.vault_schema.seed import draft_registry
from features.vault_schema.cli import main

FIXTURE = Path(__file__).parent / "fixtures" / "vault"


def draft():
    files = list(walk_vault(FIXTURE, ("Private",)))
    notes = [read_note(FIXTURE, p) for p, md in files if md]
    others = [p for p, md in files if not md]
    return draft_registry(notes, others, ("Private",))


def test_draft_is_a_valid_registry():
    reg = parse_registry(draft())
    assert set(reg.types) == {"task", "project", "thinking", "image-stub", "widget"}
    assert reg.exclude == ("Private",)


def test_inference():
    task = draft()["types"]["task"]["fields"]
    assert task["status"]["type"] == "enum"
    assert task["status"]["values"] == ["active", "banana", "deferred", "done", "queued"]
    assert task["project"] == {"type": "link", "to": ["project", "thinking"], "required": True}
    assert task["created"] == {"type": "date"}
    assert task["colour"] == {"type": "text"}


def test_status_not_required_when_missing_on_one_note():
    assert "required" not in draft()["types"]["task"]["fields"]["status"]


def test_map_inference():
    project = draft()["types"]["project"]["fields"]
    assert project["name"] == {"type": "text"}


def test_seed_cli_prints_yaml(capsys):
    code = main(["seed", "--vault", str(FIXTURE), "--exclude", "Private"])
    out = capsys.readouterr().out
    assert code == 0
    assert parse_registry(yaml.safe_load(out)).types["task"]
```

- [ ] **Step 2: Run them to verify they fail**

Run: `python3 -m pytest features/vault_schema/tests/test_seed.py -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'features.vault_schema.seed'`

- [ ] **Step 3: Implement the drafter**

```python
# features/vault_schema/seed.py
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
```

Note on the `project` map test: in the fixture, `project` includes `System/Memory/mem-old.md` (raw type `project`), so the draft `project` type carries `name` and `description` as `text`. That is the memory collision (audit defect 3) showing up in the draft, and exactly what the Marlin curation in Task 10 removes with a `match` rule.

- [ ] **Step 4: Register the `seed` command in the CLI**

In `features/vault_schema/cli.py`, add to the imports:

```python
import yaml

from features.vault_schema.census import read_note, walk_vault
from features.vault_schema.seed import draft_registry
```

In `_parser()`, before `return parser, sub, common`, add:

```python
    s = sub.add_parser("seed", parents=[common], help="draft a registry from the vault's notes")
    s.add_argument("--exclude", action="append", default=[], help="directory name or glob to skip")
```

Replace the line `EXTRA_COMMANDS = {}` with:

```python
def _cmd_seed(args, vault):
    exclude = tuple(args.exclude)
    files = list(walk_vault(vault, exclude))
    notes = [read_note(vault, p) for p, is_md in files if is_md]
    others = [p for p, is_md in files if not is_md]
    sys.stdout.write(yaml.safe_dump(draft_registry(notes, others, exclude),
                                    sort_keys=False, allow_unicode=True))
    return 0


EXTRA_COMMANDS = {"seed": _cmd_seed}
```

- [ ] **Step 5: Run the tests to verify they pass**

Run: `python3 -m pytest features/vault_schema/tests -q`
Expected: all pass (`79 passed`)

- [ ] **Step 6: Commit**

```bash
git add features/vault_schema/seed.py features/vault_schema/cli.py features/vault_schema/tests/test_seed.py
git commit -m "feat(vault-schema): seed drafter and 'seed' command

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 10: Marlin registry, curated and acceptance-tested

Produces `specs/005-vault-schema/marlin-vault-schema.yaml` (the registry to be installed into the vault in plan B) and `specs/005-vault-schema/acceptance.md`. **Reads a snapshot of the vault only.**

**Files:**
- Create: `specs/005-vault-schema/marlin-vault-schema.yaml`
- Create: `specs/005-vault-schema/acceptance.md`

**Interfaces:**
- Consumes: the CLI (Tasks 8, 9).

- [ ] **Step 1: Extract the audit snapshot**

```bash
SNAP=/tmp/vault-schema-snapshot
rm -rf "$SNAP" && mkdir -p "$SNAP"
git -C ~/Documents/Obsidian/Marlin archive b3e30f6 | tar -x -C "$SNAP"
ls "$SNAP" | head
```
Expected: the vault's top-level folders (`Daily`, `Decisions`, `Tasks`, ...). If `Private/` or `_backup/` are present in the archive, they are excluded by the registry in the next steps.

- [ ] **Step 2: Draft the registry**

```bash
scripts/vault-schema seed --vault "$SNAP" --exclude _backup --exclude Private --exclude Claude \
  > specs/005-vault-schema/marlin-vault-schema.yaml
python3 -c "import yaml; print(len(yaml.safe_load(open('specs/005-vault-schema/marlin-vault-schema.yaml'))['types']))"
```
Expected: `42` (the audit's 42 distinct raw types).

- [ ] **Step 3: Curate: families**

Replace the `families:` block with:

```yaml
families:
  work: {description: "Something to do, or a container of things to do"}
  companion: {description: "A file that exists because a project exists (ADR-021 tiers)"}
  decision: {description: "A recorded architectural choice"}
  thought: {description: "Jared's own ideas at some rigor level (ADR-053 ladder)"}
  record: {description: "A dated account of what happened"}
  source: {description: "A captured external artifact or utterance"}
  thing: {description: "Something that exists in the world"}
  delivery: {description: "Content staged to leave the vault"}
  system: {description: "The prosthetic describing itself"}
```

Then set each type's `family:`

| family | types |
|---|---|
| work | task, project, fix, application, assessment |
| companion | project-changelog, project-roadmap, index |
| decision | adr, adr-pointer |
| thought | insight, thinking, essay, learning |
| record | daily, moot, journal, adl-log |
| source | quote, image, note |
| thing | hardware, person, pet, reading |
| delivery | outbox |
| system | system-doc, profile, handoff, dashboard, home_vault, seed, audit, analysis, document, reference, skill |

(`feedback`, `user`, `image-stub`, `changelog`, `roadmap` are removed or merged in Step 4.)

- [ ] **Step 4: Curate: memory, skills, and merged names**

1. Delete the `feedback` and `user` types (all 13 of their notes are in `System/Memory/`; verified 2026-09-26).
2. Add, as the **first two** entries under `types:`:

```yaml
  memory:
    family: system
    match: ["System/Memory/*"]
    fields:
      name: {type: text}
      description: {type: text}
      metadata: {type: map}
    legacy:
      fields: {type: metadata.type}
  skill:
    family: system
    match: ["System/Skills/*"]
    fields:
      name: {type: text}
      description: {type: text}
```
   and delete the drafted `skill` type (its one note is `System/Skills/orca-weekly/SKILL.md`, now matched).
3. `image`: add `legacy: {names: [image-stub]}`; delete the `image-stub` type.
4. `project-changelog`: add `legacy: {names: [changelog]}`; delete `changelog`.
5. `project-roadmap`: add `legacy: {names: [roadmap]}`; delete `roadmap`.
6. In every `to:` list, replace `feedback` and `user` with `memory`, `image-stub` with `image`, `changelog` with `project-changelog`, `roadmap` with `project-roadmap`, and remove duplicates.
7. On `project`, delete the fields that only memory files carried: `name`, `description`, `originSessionId`, `metadata`, `node_type` (whichever are present).

- [ ] **Step 5: Curate: documented enums and legacy values**

Replace each `status` field with the following (keeping `required` as drafted), and add the `legacy.values` shown:

```yaml
# task
      status: {type: enum, values: [queued, active, waiting, done, cancelled, mothballed], required: true}
    legacy:
      values:
        status: {deferred: "queued + available_from (ADR-061)"}
# project
      status: {type: enum, values: [active, complete, on-hold, evergreen, mothballed]}
    legacy:
      values:
        status: {open: "operator decision pending", proposed: "operator decision pending"}
# outbox
      status: {type: enum, values: [pending, sent, done], required: true}
    legacy:
      values:
        status:
          printed: "operator decision pending (in use, undocumented)"
          superseded: "operator decision pending (in use, undocumented)"
          draft: "operator decision pending (in use, undocumented)"
          retired: "operator decision pending (in use, undocumented)"
# insight
      status: {type: enum, values: [draft, proposed, hypothesis]}
    legacy:
      values:
        status: {"draft — awaiting examination": "draft", cruft: "operator decision pending"}
```

Where a type already has a `legacy:` block from Step 4, merge the keys into it.

- [ ] **Step 6: Curate: time fields, groups, meanings, folders, `take`**

1. `insight`: delete the `created` field; add `legacy: {fields: {created: date}}`.
2. `thinking`: delete the `date` field; add `legacy: {fields: {date: created}}`.
3. Add under `field_groups:`:
```yaml
  provenance:
    author: {type: text, meaning: "who did the write+save (ADR-047)"}
    drafted_by: {type: text, meaning: "who wrote the note prose when not the author (ADR-047)"}
    seed: {type: text, meaning: "whose idea seeded the note"}
```
   For every type **except `quote` and `reading`**: delete its own `author`, `drafted_by` and `seed` fields and add `groups: [provenance]`.
4. `quote.fields.author`: add `meaning: "the speaker (vault convention; split pending, spec open question)"`. `reading.fields.author`: add `meaning: "creator of the work"`. `adr.fields.project`: set `{type: text, required: true, meaning: "namespace display name, not a link (spec open question)"}`.
5. Add `folder:` to: task `Tasks/`, project `Projects/`, adr `Decisions/`, adr-pointer `Decisions/`, insight `Insights/`, daily `Daily/`, moot `Daily/`, quote `Quotes/`, outbox `Outbox/`, image `Images/`, thinking `Thinking/`, essay `Essays/`, hardware `Hardware/`, learning `Learning/`, reading `Reading/`, person `People/`.
6. Add the rigor-ladder middle rung (ADR-053), which has no notes yet:
```yaml
  take:
    family: thought
    folder: Takes/
    groups: [provenance]
    fields:
      date: {type: date}
```

- [ ] **Step 7: Validate the registry, then iterate to the acceptance criteria**

```bash
scripts/vault-schema drift --vault "$SNAP" --registry specs/005-vault-schema/marlin-vault-schema.yaml > /tmp/vault-schema-drift.json; echo "exit $?"
python3 - <<'EOF'
import json
d = json.load(open("/tmp/vault-schema-drift.json"))
print("notes", d["notes"], "raw types", len(d["raw_types"]))
print(d["summary"])
for kind in ("bad-enum", "missing-required", "bad-datatype"):
    for f in d["findings"]:
        if f["kind"] == kind:
            print(kind, f["path"], f["field"], f["detail"])
EOF
```

Exit 2 means the registry fails its self-check; the message names the fault. Fix it and re-run.

**Acceptance criteria (SC-001 to SC-003):**
- `notes` is **1099** and `raw types` is **42**.
- **Zero** `bad-enum`, `missing-required` and `bad-datatype` findings. These are drift that seeding must absorb. For each one listed, fix the registry, not the note:
  - `missing-required` on a note of a merged legacy name (e.g. a `changelog` note lacking `reviewed`): set that field `required: false`.
  - `missing-required` on a field moved into the `provenance` group: group fields are optional, so the source is a type-level field; set it `required: false`.
  - `bad-enum`: add the value to that type's `legacy.values` with `"operator decision pending"`.
  - `bad-datatype`: widen the field's datatype to `text`, and record the field in `acceptance.md` under *Widened*.
- Both known parse errors appear as `parse-error`: `Insights/agentic-design-pattern-decision-tree-validation.md` and `Outbox/cockpit-build-plans/2026-06-03-gv-gateway-reconcile.md`.
- Remaining invalid findings are only `link-dangling`, `link-wrong-type`, `ambiguous-link`, `parse-error` and `unregistered-type`. These are real defects the audit recorded (links, parse errors, untyped notes) and are reported, not absorbed.

- [ ] **Step 8: Write the acceptance record**

Create `specs/005-vault-schema/acceptance.md`:

````markdown
# Acceptance — Marlin registry against the audit snapshot

**Snapshot:** Marlin vault commit `b3e30f6` (the 2026-09-26 audit's commit), `git archive` to `/tmp/vault-schema-snapshot`. The live vault was not read.
**Registry:** `specs/005-vault-schema/marlin-vault-schema.yaml`
**Command:** `scripts/vault-schema drift --vault /tmp/vault-schema-snapshot --registry specs/005-vault-schema/marlin-vault-schema.yaml`

## Results

| Criterion | Expected | Observed |
|---|---|---|
| SC-001 notes parsed | 1099 | <paste `notes`> |
| SC-001 distinct raw types | 42 | <paste `len(raw_types)`> |
| SC-002 bad-enum / missing-required / bad-datatype | 0 / 0 / 0 | <paste> |
| SC-003 parse errors | the 2 known files | <paste paths> |

## Finding summary

<paste the `summary` object>

## Widened

<fields widened to `text` in Step 7, one line each with the reason, or "none">
````

Fill every `<paste …>` with the observed value from Step 7's output. No cell may be left as a placeholder.

- [ ] **Step 9: Commit**

```bash
git add specs/005-vault-schema/marlin-vault-schema.yaml specs/005-vault-schema/acceptance.md
git commit -m "spec(005): curated Marlin registry, acceptance against audit snapshot

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 11: Documentation and spec amendments

**Files:**
- Create: `features/vault_schema/README.md`
- Modify: `features/_index.md` (append a section)
- Modify: `specs/005-vault-schema/spec.md` (FR-002, FR-005, FR-008; architecture path)

- [ ] **Step 1: Write the feature README**

```markdown
# vault-schema

A declared type registry for LMF vaults. One YAML file at the vault root,
`vault-schema.yaml`, declares the vault's note types: their families, fields,
datatypes, allowed values, which link fields point at which types, and known
legacy drift. Tools read the declaration instead of hardcoding conventions
(`lmf-adr-023`, generalised).

Not to be confused with `features/schema/`, which holds JSON Schemas for LMF
package manifests.

## Commands

Run from anywhere with the launcher:

    scripts/vault-schema validate NOTE [--as REL_PATH] [--vault PATH]
    scripts/vault-schema validate - --as REL_PATH        # a draft on stdin
    scripts/vault-schema drift [--text]                   # whole-vault findings
    scripts/vault-schema render docs [--out FILE]         # generated schemas doc
    scripts/vault-schema render map                       # Mermaid diagram
    scripts/vault-schema seed [--exclude GLOB ...]        # draft a registry

Output is JSON unless `--text` is given. Exit codes: 0 no invalid findings,
1 invalid findings, 2 registry or usage error. The CLI never modifies a note;
`render docs --out` is the only command that writes a file.

## Finding kinds

Invalid: `parse-error`, `unregistered-type`, `missing-required`, `bad-enum`,
`bad-datatype`, `link-wrong-type`, `link-dangling`, `ambiguous-link`.
Informational: `legacy`, `unknown-field`.

## Modules

| Module | Responsibility |
|---|---|
| `frontmatter.py` | parse frontmatter and wikilinks (pure) |
| `registry.py` | load and self-validate the registry |
| `resolve.py` | note → type (pure) |
| `linkindex.py` | wikilink target → file, Obsidian-style (pure) |
| `validate.py` | one note → findings (pure) |
| `census.py` | walk the vault; the only module that reads notes |
| `render.py` | registry + census → docs, Mermaid (pure) |
| `seed.py` | notes → draft registry (pure) |
| `cli.py` | argument parsing, output, the one file write |

Spec: `specs/005-vault-schema/spec.md`. Tests:
`python3 -m pytest features/vault_schema/tests -q`.
```

- [ ] **Step 2: Add the feature to the inventory**

Append to `features/_index.md`:

```markdown

## Vault Schema

| Feature | Purpose | Tag |
|---|---|---|
| vault-schema | Declared type registry (`vault-schema.yaml`); validate notes, report drift, generate schema docs and a Mermaid map, draft a registry from an existing vault | [universal] |
```

- [ ] **Step 3: Amend the spec to match what was built**

In `specs/005-vault-schema/spec.md`:

- FR-002: change to "The registry declares `schema_version`, `families`, `field_groups`, `types`, and optionally `exclude` (directory names or globs the census skips, e.g. `Private`)."
- FR-005: change the datatype list to "`text | date | enum | link | bool | number | map`" (`map` added for memory files' nested `metadata:`).
- FR-008: change to "`match` resolves files that follow a foreign format by path glob (`fnmatch`, where `*` also crosses `/`), assigning the declaring type to every matched file."
- In `## Architecture`, change "LMF feature at `features/vault-schema/`" to "LMF feature at `features/vault_schema/` (underscore for Python imports), CLI `scripts/vault-schema`", and add rows for `linkindex.py`, `frontmatter.py` and `seed.py` matching the README's module table.
- Append to `## Open questions`: "**Deployment for skills.** Skills need a stable path to the CLI that does not depend on which branch `~/git/lmf` is checked out on. Decided in plan B."

- [ ] **Step 4: Run the full suite one last time**

Run: `python3 -m pytest features/vault_schema/tests -q`
Expected: `79 passed`

- [ ] **Step 5: Commit**

```bash
git add features/vault_schema/README.md features/_index.md specs/005-vault-schema/spec.md
git commit -m "docs(vault-schema): README, feature inventory, spec amendments

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```
