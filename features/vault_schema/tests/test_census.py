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


def test_unreadable_note_is_a_finding_not_a_crash(tmp_path):
    import os
    (tmp_path / "vault-schema.yaml").write_text((FIXTURE / "vault-schema.yaml").read_text())
    note = tmp_path / "locked.md"
    note.write_text("---\ntype: task\nstatus: queued\n---\n")
    os.chmod(note, 0)
    try:
        result = run_census(tmp_path, load_registry(tmp_path / "vault-schema.yaml"))
    finally:
        os.chmod(note, 0o644)
    assert [(f.path, f.kind) for f in result.findings] == [("locked.md", "parse-error")]
