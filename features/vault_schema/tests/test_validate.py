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


def test_text_accepts_yaml_auto_typed_dates():
    # Acceptance finding: `title: 2026-05-11` is text the author wrote, but YAML
    # loads it as a date. A text field must accept it.
    reg = parse_registry({
        "schema_version": 1, "families": {"record": {}},
        "types": {"daily": {"family": "record", "fields": {"title": {"type": "text"}}}},
    })
    fm = {"type": "daily", "title": datetime.date(2026, 5, 11)}
    res = resolve_type(reg, "Daily/2026-05-11.md", fm)
    assert validate_note(reg, "Daily/2026-05-11.md", fm, None, res, IDX) == []
