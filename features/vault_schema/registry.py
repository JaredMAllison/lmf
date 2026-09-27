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
