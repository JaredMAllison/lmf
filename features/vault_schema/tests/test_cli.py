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


def test_unreadable_input_file_exits_2(capsys, tmp_path):
    # Final review Important 2
    code, out, err = run(["validate", str(tmp_path / "nope.md"), "--vault", str(FIXTURE)], capsys)
    assert code == 2 and out == "" and err.startswith("vault-schema: ")
    code, _, err = run(["validate", str(FIXTURE / "Tasks"), "--vault", str(FIXTURE)], capsys)
    assert code == 2 and err.startswith("vault-schema: ")


def test_bad_date_in_vault_does_not_break_validate(capsys, tmp_path):
    # Final review Critical 1: one bad note must not crash validation of a clean draft.
    import shutil
    vault = tmp_path / "v"
    shutil.copytree(FIXTURE, vault)
    (vault / "Tasks" / "bad-date.md").write_text("---\ntype: task\nstatus: queued\ncreated: 2026-02-30\n---\n")
    code, out, _ = run(["validate", str(vault / "Tasks/good-task.md"), "--vault", str(vault)], capsys)
    assert code == 0 and json.loads(out) == []


def test_unexpected_error_exits_2(capsys, monkeypatch):
    import features.vault_schema.cli as cli
    def boom(*a, **k):
        raise RuntimeError("kaboom")
    monkeypatch.setattr(cli, "run_census", boom)
    code, out, err = run(["drift", "--vault", str(FIXTURE)], capsys)
    assert code == 2 and out == ""
    assert "kaboom" in err
