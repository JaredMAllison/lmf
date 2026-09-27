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
