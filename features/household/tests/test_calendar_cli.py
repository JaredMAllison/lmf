"""calendar sync/resolve through the real CLI and a real vdirsyncer (filesystem remote)."""
import os
import re
import stat
import sys
from pathlib import Path

import pytest

from household.__main__ import main
from household.vdir import VdirError, run_vdirsyncer
from tests.conftest import requires_icalendar, requires_vdirsyncer

pytestmark = [requires_vdirsyncer, requires_icalendar]
ROOT = Path(__file__).resolve().parent.parent


def add(vault, title="Block party", start="2031-06-01 18:00"):
    assert main(["event", "add", "--vault", str(vault), "--title", title, "--start", start]) == 0


def snapshot(vault):
    return {str(p.relative_to(vault)): p.read_bytes()
            for p in (vault / "Events").rglob("*") if p.is_file()}


def remote_ics(remote):
    return sorted(remote.glob("*.ics"))


def test_sync_pushes_new_note(vdir_pair, capsys):
    add(vdir_pair.vault)
    assert main(["calendar", "sync", "--vault", str(vdir_pair.vault)]) == 0
    files = remote_ics(vdir_pair.remote)
    assert len(files) == 1
    assert "SUMMARY:Block party" in files[0].read_text()


def test_sync_pulls_remote_edit(vdir_pair):
    v = str(vdir_pair.vault)
    add(vdir_pair.vault)
    assert main(["calendar", "sync", "--vault", v]) == 0
    f = remote_ics(vdir_pair.remote)[0]
    f.write_text(f.read_text().replace("SUMMARY:Block party", "SUMMARY:Street party"))
    assert main(["calendar", "sync", "--vault", v]) == 0
    notes = [p for p in (vdir_pair.vault / "Events").glob("*.md") if not p.name.startswith("_")]
    assert any("Street party" in p.read_text() for p in notes)
    assert not any("Block party" in p.read_text() for p in notes)


def test_sync_remote_delete_cancels(vdir_pair):
    v = str(vdir_pair.vault)
    add(vdir_pair.vault)
    add(vdir_pair.vault, title="Keeper", start="2031-06-02 18:00")
    assert main(["calendar", "sync", "--vault", v]) == 0
    gone = next(f for f in remote_ics(vdir_pair.remote) if "Block party" in f.read_text())
    gone.unlink()
    assert main(["calendar", "sync", "--vault", v]) == 0
    notes = {p.name: p.read_text() for p in (vdir_pair.vault / "Events").glob("*.md")
             if not p.name.startswith("_")}
    assert "status: cancelled" in notes["block-party.md"]
    assert "status: cancelled" not in notes["keeper.md"]


def test_emptied_remote_needs_force(vdir_pair, capsys):
    v = str(vdir_pair.vault)
    add(vdir_pair.vault)
    assert main(["calendar", "sync", "--vault", v]) == 0
    remote_ics(vdir_pair.remote)[0].unlink()
    capsys.readouterr()
    assert main(["calendar", "sync", "--vault", v]) == 1
    assert "--force" in capsys.readouterr().err
    assert main(["calendar", "sync", "--force", "--vault", v]) == 0
    note = next(p for p in (vdir_pair.vault / "Events").glob("*.md") if not p.name.startswith("_"))
    assert "status: cancelled" in note.read_text()


def test_no_network_runs_reconcile_only(vdir_pair, capsys):
    add(vdir_pair.vault)
    assert main(["calendar", "sync", "--no-network", "--vault", str(vdir_pair.vault)]) == 0
    assert remote_ics(vdir_pair.remote) == []          # nothing pushed
    assert list((vdir_pair.vault / "Events" / ".ics").glob("*.ics"))  # but .ics written


def test_conflict_is_reported_with_resolve_command(vdir_pair, capsys):
    v = str(vdir_pair.vault)
    add(vdir_pair.vault)
    main(["calendar", "sync", "--vault", v])
    note = next(p for p in (vdir_pair.vault / "Events").glob("*.md") if not p.name.startswith("_"))
    note.write_text(note.read_text().replace("Block party", "Note side"))
    f = remote_ics(vdir_pair.remote)[0]
    f.write_text(f.read_text().replace("SUMMARY:Block party", "SUMMARY:Phone side"))
    capsys.readouterr()
    assert main(["calendar", "sync", "--vault", v]) == 0
    out = capsys.readouterr().out
    assert "conflict" in out and "calendar resolve" in out and "--keep" in out
    assert main(["calendar", "resolve", "Note side", "--keep", "note", "--vault", v]) == 0
    assert "sync_conflict" not in note.read_text() or "sync_conflict: false" in note.read_text()


def test_resolve_unknown_event_exits_1(vdir_pair, capsys):
    assert main(["calendar", "resolve", "nothing", "--keep", "note",
                 "--vault", str(vdir_pair.vault)]) == 1
    assert capsys.readouterr().err.startswith("error:")


def test_vdirsyncer_failure_touches_nothing(vdir_pair, tmp_path, capsys):
    add(vdir_pair.vault)
    bad = tmp_path / "bad.conf"
    bad.write_text(vdir_pair.config.read_text().replace(str(vdir_pair.remote),
                                                        str(tmp_path / "nope")))
    (vdir_pair.vault / "household.yaml").write_text(
        (vdir_pair.vault / "household.yaml").read_text().replace(str(vdir_pair.config), str(bad)))
    before = snapshot(vdir_pair.vault)
    assert main(["calendar", "sync", "--vault", str(vdir_pair.vault)]) == 1
    assert snapshot(vdir_pair.vault) == before
    err = capsys.readouterr().err
    assert "vdirsyncer" in err and "Traceback" not in err


def test_missing_vdirsyncer_config_file_is_error(vdir_pair, capsys):
    vdir_pair.config.unlink()
    before = snapshot(vdir_pair.vault)
    assert main(["calendar", "sync", "--vault", str(vdir_pair.vault)]) == 1
    assert "vdirsyncer" in capsys.readouterr().err
    assert snapshot(vdir_pair.vault) == before


def test_relative_config_resolves_against_vault(vdir_pair, monkeypatch, tmp_path):
    vault = vdir_pair.vault
    (vault / "vdirsyncer.conf").write_text(vdir_pair.config.read_text())
    y = (vault / "household.yaml").read_text().replace(str(vdir_pair.config), "vdirsyncer.conf")
    (vault / "household.yaml").write_text(y)
    monkeypatch.chdir(tmp_path)               # cwd is NOT the vault
    add(vault)
    assert main(["calendar", "sync", "--vault", str(vault)]) == 0
    assert len(remote_ics(vdir_pair.remote)) == 1


def test_missing_timezone_is_config_error(vdir_pair, capsys):
    y = (vdir_pair.vault / "household.yaml").read_text()
    (vdir_pair.vault / "household.yaml").write_text(re.sub(r"timezone:.*\n", "", y))
    assert main(["calendar", "sync", "--vault", str(vdir_pair.vault)]) == 1
    assert "timezone" in capsys.readouterr().err


def test_missing_vdirsyncer_config_key_is_config_error(vault, capsys):
    (vault / "household.yaml").write_text(
        (vault / "household.yaml").read_text() + "timezone: America/Los_Angeles\n")
    assert main(["calendar", "sync", "--vault", str(vault)]) == 1
    assert "vdirsyncer_config" in capsys.readouterr().err


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores directory permissions")
def test_push_failure_after_reconcile_keeps_local_changes(vdir_pair, capsys):
    add(vdir_pair.vault)
    vdir_pair.remote.chmod(stat.S_IRUSR | stat.S_IXUSR)
    try:
        assert main(["calendar", "sync", "--vault", str(vdir_pair.vault)]) == 1
    finally:
        vdir_pair.remote.chmod(stat.S_IRWXU)
    err = capsys.readouterr().err
    assert "saved" in err and "next sync" in err
    assert list((vdir_pair.vault / "Events" / ".ics").glob("*.ics"))   # reconcile did run
    assert main(["calendar", "sync", "--vault", str(vdir_pair.vault)]) == 0   # and it recovers
    assert len(remote_ics(vdir_pair.remote)) == 1


def test_mass_vanish_guard_message_names_force(vdir_pair, capsys):
    v = str(vdir_pair.vault)
    for i in range(5):
        add(vdir_pair.vault, title=f"Event {i}", start=f"2031-07-0{i + 1}")
    assert main(["calendar", "sync", "--vault", v]) == 0
    for f in remote_ics(vdir_pair.remote)[:4]:
        f.unlink()
    capsys.readouterr()
    assert main(["calendar", "sync", "--vault", v]) == 1
    err = capsys.readouterr().err
    assert "--force" in err and "only if" in err
    assert main(["calendar", "sync", "--force", "--vault", v]) == 0


def test_run_vdirsyncer_wrapper_errors(tmp_path):
    with pytest.raises(VdirError, match="not a file"):
        run_vdirsyncer(tmp_path / "missing.conf", "sync")


def test_example_config_has_no_secrets():
    text = (ROOT / "template" / "vdirsyncer.conf.example").read_text()
    for key in ("client_secret", "client_id", "password", "username"):
        for m in re.finditer(rf"^\s*#?\s*{key}\s*=\s*(.*)$", text, re.M):
            assert False, f"{key} must use fetch, found literal: {m.group(0)}"
    assert 'fetch = ["command", "secret-tool"' in text
    assert "google_calendar" in text and "caldav" in text
    assert "token_file" in text and "~" in text   # outside the vault
