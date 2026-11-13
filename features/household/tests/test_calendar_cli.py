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
    """Every file under Events/ except the (empty) sync lock, which any run may create."""
    return {str(p.relative_to(vault)): p.read_bytes()
            for p in (vault / "Events").rglob("*") if p.is_file() and p.name != ".sync.lock"}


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


def note_texts(vault):
    return {p.name: p.read_text() for p in (vault / "Events").glob("*.md")
            if not p.name.startswith("_")}


def local_ics(vault):
    return sorted((vault / "Events" / ".ics").glob("*.ics"))


def test_local_wipe_refused_remote_intact(vdir_pair, capsys):
    v = str(vdir_pair.vault)
    add(vdir_pair.vault)
    add(vdir_pair.vault, title="Second", start="2031-06-02 18:00")
    assert main(["calendar", "sync", "--vault", v]) == 0
    notes_before = note_texts(vdir_pair.vault)
    for f in local_ics(vdir_pair.vault):
        f.unlink()
    for extra in ([], ["--force"]):
        capsys.readouterr()
        assert main(["calendar", "sync", *extra, "--vault", v]) == 1
        err = capsys.readouterr().err
        assert "git checkout" in err and "Traceback" not in err
        assert len(remote_ics(vdir_pair.remote)) == 2
        assert note_texts(vdir_pair.vault) == notes_before
        assert not any("cancelled" in t for t in note_texts(vdir_pair.vault).values())


def test_partial_local_deletion_refused_before_vdirsyncer(vdir_pair, capsys):
    v = str(vdir_pair.vault)
    for i in range(5):
        add(vdir_pair.vault, title=f"Event {i}", start=f"2031-07-0{i + 1}")
    assert main(["calendar", "sync", "--vault", v]) == 0
    notes_before = note_texts(vdir_pair.vault)
    for f in local_ics(vdir_pair.vault)[:2]:
        f.unlink()
    assert main(["calendar", "sync", "--vault", v]) == 1
    assert "2 calendar file(s)" in capsys.readouterr().err
    assert len(remote_ics(vdir_pair.remote)) == 5
    assert note_texts(vdir_pair.vault) == notes_before


def test_emptied_remote_fails_closed(vdir_pair, capsys):
    v = str(vdir_pair.vault)
    add(vdir_pair.vault)
    assert main(["calendar", "sync", "--vault", v]) == 0
    notes_before = note_texts(vdir_pair.vault)
    ics_before = [f.read_bytes() for f in local_ics(vdir_pair.vault)]
    remote_ics(vdir_pair.remote)[0].unlink()
    for extra in ([], ["--force"]):
        capsys.readouterr()
        assert main(["calendar", "sync", *extra, "--vault", v]) == 1
        err = capsys.readouterr().err
        assert "shared calendar appears empty" in err and "SOPs/calendar.md" in err
        assert note_texts(vdir_pair.vault) == notes_before
        assert [f.read_bytes() for f in local_ics(vdir_pair.vault)] == ics_before


def fail_a_push(pair, title="Note edit"):
    """Sync once, edit the note, then run a sync whose push fails (read-only remote)."""
    v = str(pair.vault)
    add(pair.vault)
    assert main(["calendar", "sync", "--vault", v]) == 0
    note = next(iter((pair.vault / "Events").glob("block-party.md")))
    note.write_text(note.read_text().replace("Block party", title))
    pair.remote.chmod(stat.S_IRUSR | stat.S_IXUSR)
    try:
        assert main(["calendar", "sync", "--vault", v]) == 1
    finally:
        pair.remote.chmod(stat.S_IRWXU)
    return note


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores directory permissions")
def test_push_failure_then_phone_edit_is_conflict(vdir_pair, capsys):
    note = fail_a_push(vdir_pair)
    assert "will be flagged as conflicts" in capsys.readouterr().err
    f = remote_ics(vdir_pair.remote)[0]
    f.write_text(f.read_text().replace("SUMMARY:Block party", "SUMMARY:Phone edit"))
    assert main(["calendar", "sync", "--vault", str(vdir_pair.vault)]) == 0
    text = note.read_text()
    assert "Note edit" in text and "sync_conflict: true" in text
    assert len(remote_ics(vdir_pair.remote)) == 1


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores directory permissions")
def test_retry_after_push_failure_converges(vdir_pair):
    note = fail_a_push(vdir_pair)
    assert main(["calendar", "sync", "--vault", str(vdir_pair.vault)]) == 0
    assert "sync_conflict: true" not in note.read_text()
    assert "SUMMARY:Note edit" in remote_ics(vdir_pair.remote)[0].read_text()
    assert main(["calendar", "sync", "--vault", str(vdir_pair.vault)]) == 0   # stays quiet
    assert "sync_conflict: true" not in note.read_text()


def cancelled_count(vault):
    return sum("status: cancelled" in t for t in note_texts(vault).values())


def test_mass_remote_deletion_then_force_converges(vdir_pair, capsys):
    v = str(vdir_pair.vault)
    for i in range(8):
        add(vdir_pair.vault, title=f"Event {i}", start=f"2031-07-0{i + 1}")
    assert main(["calendar", "sync", "--vault", v]) == 0
    for f in remote_ics(vdir_pair.remote)[:5]:
        f.unlink()
    capsys.readouterr()
    assert main(["calendar", "sync", "--vault", v]) == 1
    err = capsys.readouterr().err
    assert "calendar sync --force" in err and "only if" in err
    marker = vdir_pair.vault / "Events" / ".pulled-deletions.json"
    assert marker.is_file() and cancelled_count(vdir_pair.vault) == 0
    assert main(["calendar", "sync", "--force", "--vault", v]) == 0
    assert cancelled_count(vdir_pair.vault) == 5 and not marker.exists()
    capsys.readouterr()
    assert main(["calendar", "sync", "--vault", v]) == 0
    assert "calendar synced" in capsys.readouterr().out
    assert cancelled_count(vdir_pair.vault) == 5
    # the 3 survivors are untouched; the 5 cancelled copies are the only other uploads
    texts = [f.read_text() for f in remote_ics(vdir_pair.remote)]
    assert sum("STATUS:CANCELLED" in t for t in texts) == len(texts) - 3
    assert len(texts) <= 8


def test_no_network_local_loss_refused(vdir_pair, capsys):
    v = str(vdir_pair.vault)
    for i in range(4):
        add(vdir_pair.vault, title=f"Event {i}", start=f"2031-07-0{i + 1}")
    assert main(["calendar", "sync", "--vault", v]) == 0
    local_ics(vdir_pair.vault)[0].unlink()
    notes_before, ics_before = note_texts(vdir_pair.vault), snapshot(vdir_pair.vault)
    for extra in ([], ["--force"]):
        assert main(["calendar", "sync", "--no-network", *extra, "--vault", v]) == 1
        assert note_texts(vdir_pair.vault) == notes_before
        assert snapshot(vdir_pair.vault) == ics_before
        assert len(local_ics(vdir_pair.vault)) == 3
    assert len(remote_ics(vdir_pair.remote)) == 4


def test_marker_does_not_exempt_other_local_losses(vdir_pair, capsys):
    v = str(vdir_pair.vault)
    for i in range(8):
        add(vdir_pair.vault, title=f"Event {i}", start=f"2031-07-0{i + 1}")
    assert main(["calendar", "sync", "--vault", v]) == 0
    for f in remote_ics(vdir_pair.remote)[:5]:
        f.unlink()
    assert main(["calendar", "sync", "--vault", v]) == 1      # writes the marker
    lost = local_ics(vdir_pair.vault)[0]                       # a DIFFERENT, surviving file
    lost.unlink()
    notes_before = note_texts(vdir_pair.vault)
    capsys.readouterr()
    assert main(["calendar", "sync", "--force", "--vault", v]) == 1
    assert "1 calendar file(s)" in capsys.readouterr().err
    assert note_texts(vdir_pair.vault) == notes_before
    assert len(remote_ics(vdir_pair.remote)) == 3


def phone_ics(n: int) -> str:
    return ("BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//phone//EN\r\nBEGIN:VEVENT\r\n"
            f"UID:phone-{n}\r\nDTSTAMP:20261101T000000Z\r\nDTSTART;VALUE=DATE:203108{n + 1:02d}\r\n"
            f"SUMMARY:Phone event {n}\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n")


def test_stale_marker_entry_pruned_when_file_returns(vdir_pair, capsys):
    v = str(vdir_pair.vault)
    for i in range(10):                      # phone-origin: same file name on both sides
        (vdir_pair.remote / f"phone-{i}.ics").write_text(phone_ics(i))
    assert main(["calendar", "sync", "--vault", v]) == 0
    for i in range(7):
        (vdir_pair.remote / f"phone-{i}.ics").unlink()
    assert main(["calendar", "sync", "--vault", v]) == 1           # refuses, writes marker
    marker = vdir_pair.vault / "Events" / ".pulled-deletions.json"
    assert "phone-0.ics" in marker.read_text()
    (vdir_pair.remote / "phone-0.ics").write_text(phone_ics(0))    # the remote re-creates one
    assert main(["calendar", "sync", "--vault", v]) == 1           # still refuses the rest
    assert (vdir_pair.vault / "Events" / ".ics" / "phone-0.ics").is_file()
    assert "phone-0.ics" not in marker.read_text()
    (vdir_pair.vault / "Events" / ".ics" / "phone-0.ics").unlink() # now a real local loss
    capsys.readouterr()
    assert main(["calendar", "sync", "--vault", v]) == 1
    assert "1 calendar file(s)" in capsys.readouterr().err
    assert (vdir_pair.remote / "phone-0.ics").is_file()


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores directory permissions")
def test_resolve_keep_note_after_push_failure_reaches_remote(vdir_pair):
    v = str(vdir_pair.vault)
    note = fail_a_push(vdir_pair)
    f = remote_ics(vdir_pair.remote)[0]
    f.write_text(f.read_text().replace("SUMMARY:Block party", "SUMMARY:Phone edit"))
    assert main(["calendar", "sync", "--vault", v]) == 0
    assert "sync_conflict: true" in note.read_text()
    assert main(["calendar", "resolve", "Note edit", "--keep", "note", "--vault", v]) == 0
    assert main(["calendar", "sync", "--vault", v]) == 0
    assert "SUMMARY:Note edit" in remote_ics(vdir_pair.remote)[0].read_text()
    assert "sync_conflict: true" not in note.read_text()


def test_run_vdirsyncer_wrapper_errors(tmp_path):
    with pytest.raises(VdirError, match="not a file"):
        run_vdirsyncer(tmp_path / "missing.conf", "sync")


def test_example_config_has_no_secrets():
    text = (ROOT / "template" / "vdirsyncer.conf.example").read_text()
    assert not re.search(r"://[^/\s]*@", text), "no credentials in URLs"
    assert not re.search(r"^\s*#?\s*token\s*=", text, re.M), "no inline token"
    for key in ("client_secret", "client_id", "password", "username"):
        for m in re.finditer(rf"^\s*#?\s*{key}\s*=\s*(.*)$", text, re.M):
            assert False, f"{key} must use fetch, found literal: {m.group(0)}"
    assert 'fetch = ["command", "secret-tool"' in text
    assert "google_calendar" in text and "caldav" in text
    assert "token_file" in text and "~" in text   # outside the vault


# ---- final-review fix wave (R2-17, R2-18, I1, I2, I5) ----
import json  # noqa: E402

import household.__main__ as cli  # noqa: E402


def during_push(monkeypatch, hook):
    """Run `hook` right before vdirsyncer's 2nd `sync` call (the push) of the next run: a phone
    edit landing between our reconcile and our push. Real vdirsyncer does the rest."""
    real = cli.run_vdirsyncer
    calls = []

    def wrapped(config, *args):
        if args == ("sync",):
            calls.append(args)
            if len(calls) == 2:
                hook()
        return real(config, *args)
    monkeypatch.setattr(cli, "run_vdirsyncer", wrapped)
    return lambda: monkeypatch.setattr(cli, "run_vdirsyncer", real)


def remote_with(remote, text):
    return next(f for f in remote_ics(remote) if text in f.read_text())


def log_records(vault):
    return [json.loads(ln) for ln in
            (vault / "Logs" / "household.log").read_text().splitlines()]


def test_push_phase_phone_edit_becomes_conflict_not_overwrite(vdir_pair, monkeypatch, capsys):
    """Scenario A (R2-17): the seat edits the note; a phone edits the same event while our
    push runs, so vdirsyncer's 'b wins' copies the phone version over our .ics. The seat's
    edit must survive as a conflict, and the log must not claim our write landed."""
    v = str(vdir_pair.vault)
    add(vdir_pair.vault)
    assert main(["calendar", "sync", "--vault", v]) == 0
    note = vdir_pair.vault / "Events" / "block-party.md"
    note.write_text(note.read_text().replace("Block party", "Seat edit"))

    def phone_edit():
        f = remote_with(vdir_pair.remote, "SUMMARY:Block party")
        f.write_text(f.read_text().replace("SUMMARY:Block party", "SUMMARY:Phone edit"))
    restore = during_push(monkeypatch, phone_edit)
    assert main(["calendar", "sync", "--vault", v]) == 0
    restore()
    assert "during the push" in capsys.readouterr().out
    out = log_records(vdir_pair.vault)[-1]["outcome"]
    assert out["report"]["ics_written"] == []
    assert [d["title"] for d in out["changed_during_push"]] == ["Seat edit"]
    assert main(["calendar", "sync", "--vault", v]) == 0
    text = note.read_text()
    assert "Seat edit" in text and "sync_conflict: true" in text
    assert "SUMMARY:Phone edit" in remote_ics(vdir_pair.remote)[0].read_text()


def test_push_phase_phone_delete_cancels_next_run(vdir_pair, monkeypatch, capsys):
    """Scenario B (I1): a phone deletes an event while our push runs. The next run must
    cancel the note normally, not refuse forever with restore advice."""
    v = str(vdir_pair.vault)
    add(vdir_pair.vault)
    add(vdir_pair.vault, title="Keeper", start="2031-06-02 18:00")
    assert main(["calendar", "sync", "--vault", v]) == 0
    restore = during_push(monkeypatch,
                          lambda: remote_with(vdir_pair.remote, "Block party").unlink())
    capsys.readouterr()
    assert main(["calendar", "sync", "--vault", v]) == 0
    restore()
    assert "'Block party' was deleted on the calendar during the push" in capsys.readouterr().out
    assert main(["calendar", "sync", "--vault", v]) == 0
    assert main(["calendar", "sync", "--vault", v]) == 0
    notes = note_texts(vdir_pair.vault)
    assert "status: cancelled" in notes["block-party.md"]
    assert "status: cancelled" not in notes["keeper.md"]
    assert not (vdir_pair.vault / "Events" / ".pulled-deletions.json").exists()


def test_restored_old_ics_is_conflict_not_revert(vdir_pair, capsys):
    """Scenario C (R2-18): a git restore puts back an older .ics. Its SEQUENCE is below what
    we last wrote, so it is a stale copy: flag a conflict, never adopt it into the note."""
    v = str(vdir_pair.vault)
    add(vdir_pair.vault)
    assert main(["calendar", "sync", "--vault", v]) == 0
    committed = {f.name: f.read_bytes() for f in local_ics(vdir_pair.vault)}   # "git commit"
    note = vdir_pair.vault / "Events" / "block-party.md"
    note.write_text(note.read_text().replace("Block party", "Moved party"))
    assert main(["calendar", "sync", "--vault", v]) == 0
    for f in local_ics(vdir_pair.vault):
        f.unlink()
    for name, data in committed.items():                                     # "git checkout"
        (vdir_pair.vault / "Events" / ".ics" / name).write_bytes(data)
    capsys.readouterr()
    assert main(["calendar", "sync", "--vault", v]) == 0
    assert "conflict" in capsys.readouterr().out
    text = note.read_text()
    assert "Moved party" in text and "sync_conflict: true" in text
    assert main(["calendar", "resolve", "Moved party", "--keep", "note", "--vault", v]) == 0
    assert main(["calendar", "sync", "--vault", v]) == 0
    assert "SUMMARY:Moved party" in remote_ics(vdir_pair.remote)[0].read_text()
    assert "Moved party" in note.read_text()


def make_conflict(pair):
    v = str(pair.vault)
    add(pair.vault)
    add(pair.vault, title="Keeper", start="2031-06-02 18:00")
    assert main(["calendar", "sync", "--vault", v]) == 0
    note = pair.vault / "Events" / "block-party.md"
    note.write_text(note.read_text().replace("Block party", "Note side"))
    f = remote_with(pair.remote, "SUMMARY:Block party")
    f.write_text(f.read_text().replace("SUMMARY:Block party", "SUMMARY:Phone side"))
    assert main(["calendar", "sync", "--vault", v]) == 0
    assert "sync_conflict: true" in note.read_text()
    return note


def test_phone_delete_of_conflicted_event_does_not_halt_sync(vdir_pair):
    """Scenario D (I2): a phone deletes an event whose note is in conflict. The note is
    skipped, so its marker entry must survive; later runs must not refuse."""
    v = str(vdir_pair.vault)
    note = make_conflict(vdir_pair)
    remote_with(vdir_pair.remote, "Phone side").unlink()
    assert main(["calendar", "sync", "--vault", v]) == 0
    assert main(["calendar", "sync", "--vault", v]) == 0
    assert main(["calendar", "sync", "--vault", v]) == 0
    assert "Note side" in note.read_text() and "sync_conflict: true" in note.read_text()
    assert main(["calendar", "resolve", "Note side", "--keep", "note", "--vault", v]) == 0
    assert main(["calendar", "sync", "--vault", v]) == 0
    assert any("SUMMARY:Note side" in f.read_text() for f in remote_ics(vdir_pair.remote))
    assert not (vdir_pair.vault / "Events" / ".pulled-deletions.json").exists()


def test_integrity_refusal_names_resolve_for_conflicted_note(vdir_pair, capsys):
    v = str(vdir_pair.vault)
    make_conflict(vdir_pair)
    lost = next(f for f in local_ics(vdir_pair.vault) if "Phone side" in f.read_text())
    lost.unlink()
    capsys.readouterr()
    assert main(["calendar", "sync", "--vault", v]) == 1
    err = capsys.readouterr().err
    assert "calendar resolve" in err and "Note side" in err


def test_sync_lock_refuses_a_second_run(vdir_pair, capsys):
    """I5: the timer and a hand-run sync must not interleave. While another run holds the
    lock, sync and resolve refuse and touch nothing."""
    import fcntl
    v = str(vdir_pair.vault)
    add(vdir_pair.vault)
    lock = vdir_pair.vault / "Events" / ".sync.lock"
    with open(lock, "a") as held:
        fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
        before = snapshot(vdir_pair.vault)
        for argv in (["calendar", "sync"], ["calendar", "resolve", "Block", "--keep", "note"]):
            capsys.readouterr()
            assert main([*argv, "--vault", v]) == 1
            assert "another calendar sync is running" in capsys.readouterr().err
            assert log_records(vdir_pair.vault)[-1]["status"] == "refused"
        assert snapshot(vdir_pair.vault) == before
        assert remote_ics(vdir_pair.remote) == []
    assert main(["calendar", "sync", "--vault", v]) == 0      # released: works again


def test_phone_edit_after_unlanded_write_is_not_called_stale(vdir_pair, monkeypatch):
    """The R2-18 guard compares against the SEQUENCE of the last copy both sides agreed on,
    not against our rewrite floor (R2-14), which can hold a write that never landed. Phones
    often edit a title without raising SEQUENCE; that must still be adopted."""
    v = str(vdir_pair.vault)
    add(vdir_pair.vault)
    assert main(["calendar", "sync", "--vault", v]) == 0
    note = vdir_pair.vault / "Events" / "block-party.md"
    note.write_text(note.read_text().replace("Block party", "Seat edit"))

    def phone_edit():
        f = remote_with(vdir_pair.remote, "SUMMARY:Block party")
        f.write_text(f.read_text().replace("SUMMARY:Block party", "SUMMARY:Phone edit"))
    restore = during_push(monkeypatch, phone_edit)
    assert main(["calendar", "sync", "--vault", v]) == 0      # our write did not land
    restore()
    assert main(["calendar", "sync", "--vault", v]) == 0      # -> conflict
    assert main(["calendar", "resolve", "Seat edit", "--keep", "calendar", "--vault", v]) == 0
    assert main(["calendar", "sync", "--vault", v]) == 0
    f = remote_ics(vdir_pair.remote)[0]                       # phone retitles, SEQUENCE kept
    f.write_text(f.read_text().replace("SUMMARY:Phone edit", "SUMMARY:Phone again"))
    assert main(["calendar", "sync", "--vault", v]) == 0
    text = note.read_text()
    assert "Phone again" in text and "sync_conflict: true" not in text


# ---- residual fix pass (R-1, R-2, R-3, M2, M4) ----

def failing_push(monkeypatch, hook):
    """Like during_push, but the push itself fails after `hook` ran: vdirsyncer removed or
    changed files in Events/.ics and then exited non-zero."""
    real = cli.run_vdirsyncer
    calls = []

    def wrapped(config, *args):
        if args == ("sync",):
            calls.append(args)
            if len(calls) == 2:
                hook()
                raise VdirError("vdirsyncer sync failed: upload error", exit_code=1,
                                stderr="error: upload error\n")
        return real(config, *args)
    monkeypatch.setattr(cli, "run_vdirsyncer", wrapped)
    return lambda: monkeypatch.setattr(cli, "run_vdirsyncer", real)


def test_failed_push_records_its_deletions(vdir_pair, monkeypatch, capsys):
    """R-1: a phone deletion lands during a push that then fails (vdirsyncer already removed
    Events/.ics/X). The next run must cancel the note normally: no integrity refusal, no
    'restore' that would bring the deleted event back. M3: the failed run must not claim
    calendar copies were written."""
    v = str(vdir_pair.vault)
    add(vdir_pair.vault)
    add(vdir_pair.vault, title="Keeper", start="2031-06-02 18:00")
    assert main(["calendar", "sync", "--vault", v]) == 0
    keeper = vdir_pair.vault / "Events" / "keeper.md"
    keeper.write_text(keeper.read_text().replace("Keeper", "Kept edit"))
    local_x = next(f for f in local_ics(vdir_pair.vault) if "Block party" in f.read_text())

    def phone_delete_then_fail():
        remote_with(vdir_pair.remote, "Block party").unlink()
        local_x.unlink()                     # what vdirsyncer's pull half did before failing
    restore = failing_push(monkeypatch, phone_delete_then_fail)
    capsys.readouterr()
    assert main(["calendar", "sync", "--vault", v]) == 1
    restore()
    out = capsys.readouterr().out
    assert "wrote calendar copy" not in out
    rec = log_records(vdir_pair.vault)[-1]["outcome"]
    assert rec["report"]["ics_written"] == []
    assert [d["title"] for d in rec["ics_not_pushed"]] == ["Kept edit"]
    marker = json.loads((vdir_pair.vault / "Events" / ".pulled-deletions.json").read_text())
    assert [e["name"] for e in marker["pulled"]] == [local_x.name]
    assert main(["calendar", "sync", "--vault", v]) == 0
    notes = note_texts(vdir_pair.vault)
    assert "status: cancelled" in notes["block-party.md"]
    assert "status: cancelled" not in notes["keeper.md"]
    assert all("STATUS:CANCELLED" in f.read_text()
               for f in remote_ics(vdir_pair.remote) if "Block party" in f.read_text())
    assert any("SUMMARY:Kept edit" in f.read_text() for f in remote_ics(vdir_pair.remote))
    assert main(["calendar", "sync", "--vault", v]) == 0
    assert not (vdir_pair.vault / "Events" / ".pulled-deletions.json").exists()


def test_resolve_drops_its_kept_marker_entry(vdir_pair, capsys):
    """R-2: a phone deletes a conflicted event (its marker entry is kept, I2), then the seat
    resolves --keep note. If the re-written .ics is lost before the next sync, that must not
    count as the calendar's deletion: no silent cancel of the event the seat kept."""
    v = str(vdir_pair.vault)
    note = make_conflict(vdir_pair)
    remote_with(vdir_pair.remote, "Phone side").unlink()
    assert main(["calendar", "sync", "--vault", v]) == 0
    assert main(["calendar", "resolve", "Note side", "--keep", "note", "--vault", v]) == 0
    assert not (vdir_pair.vault / "Events" / ".pulled-deletions.json").exists()
    next(f for f in local_ics(vdir_pair.vault) if "Note side" in f.read_text()).unlink()
    capsys.readouterr()
    assert main(["calendar", "sync", "--vault", v]) == 1      # integrity refusal, not a cancel
    assert "missing from Events/.ics" in capsys.readouterr().err
    assert "status: cancelled" not in note.read_text()


def test_resolve_keep_calendar_on_phone_deleted_event_explains(vdir_pair, capsys):
    """M2: the calendar deleted a conflicted event. --keep calendar has nothing to keep; the
    message must say the calendar deleted it and that --keep note puts it back."""
    v = str(vdir_pair.vault)
    note = make_conflict(vdir_pair)
    remote_with(vdir_pair.remote, "Phone side").unlink()
    assert main(["calendar", "sync", "--vault", v]) == 0
    before = snapshot(vdir_pair.vault)
    capsys.readouterr()
    assert main(["calendar", "resolve", "Note side", "--keep", "calendar", "--vault", v]) == 1
    err = capsys.readouterr().err
    assert "the calendar deleted 'Note side'" in err and "--keep note" in err
    assert snapshot(vdir_pair.vault) == before
    assert "sync_conflict: true" in note.read_text()
