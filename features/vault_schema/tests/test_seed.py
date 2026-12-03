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
