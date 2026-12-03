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


def test_scalar_where_list_expected_is_one_item():
    # Final review Important 4: a missing '- ' must not split strings into characters.
    data = copy_base()
    data["exclude"] = "Private"
    data["types"]["task"]["match"] = "Tasks/*"
    data["types"]["task"]["fields"]["status"]["values"] = "queued"
    data["types"]["project"]["legacy"]["names"] = "proj"
    data["types"]["task"]["groups"] = "provenance"
    reg = parse_registry(data)
    assert reg.exclude == ("Private",)
    assert reg.types["task"].match == ("Tasks/*",)
    assert reg.types["task"].fields["status"].values == ("queued",)
    assert reg.types["project"].legacy_names == ("proj",)
    assert "author" in reg.types["task"].fields


def test_non_list_non_string_where_list_expected_fails():
    data = copy_base()
    data["exclude"] = {"Private": True}
    with pytest.raises(RegistryError, match="exclude"):
        parse_registry(data)


def test_wrong_shapes_fail_with_named_fault():
    # Final review Important 3
    for mutate, needle in [
        (lambda d: d.__setitem__("families", ["work"]), "families"),
        (lambda d: d["types"].__setitem__("task", "hello"), "type task"),
        (lambda d: d["types"]["task"]["fields"].__setitem__("status", "enum"), "field 'status'"),
        (lambda d: d.__setitem__("types", ["task"]), "types"),
    ]:
        data = copy_base()
        mutate(data)
        with pytest.raises(RegistryError, match=needle):
            parse_registry(data)


def test_unhashable_yaml_key_fails(tmp_path):
    p = tmp_path / "vault-schema.yaml"
    p.write_text("? [a]\n: 1\n")
    with pytest.raises(RegistryError, match="unhashable"):
        load_registry(p)


def test_non_utf8_registry_fails(tmp_path):
    p = tmp_path / "vault-schema.yaml"
    p.write_bytes(b"schema_version: 1\nfamilies: {w\xff: {}}\n")
    with pytest.raises(RegistryError, match="cannot read"):
        load_registry(p)
