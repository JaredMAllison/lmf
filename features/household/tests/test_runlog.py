"""The run log: one append-only JSON line per invocation, never changing a command's result."""
import json
import stat
from datetime import date

import pytest

from household.__main__ import main
from household.runlog import append_run
from tests.conftest import requires_hledger, requires_icalendar

TODAY = date(2026, 11, 12)


def write_bill(vault, stem="power", title="Power", goal="2026-11-20"):
    (vault / "Bills" / f"{stem}.md").write_text(
        f"---\ntitle: {title}\npayee: Acme\namount: 50.00\ncategory: utilities\n"
        f"recurrence: monthly\ndue_day: 20\ngoal_date: {goal}\n"
        f"paid_from: shared\nstatus: queued\n---\nbody\n")


def log_lines(vault):
    p = vault / "Logs" / "household.log"
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()] if p.exists() else []


def opened(vault):
    assert main(["open", "--vault", str(vault), "--date", "2026-01-01", "--balance", "1000"]) == 0


def run(vault, *argv):
    return main([argv[0], *argv[1:], "--vault", str(vault)]) if argv[0] not in (
        "event", "calendar") else main([*argv, "--vault", str(vault)])


@requires_hledger
@requires_icalendar
@pytest.mark.parametrize("argv", [
    ["open", "--date", "2026-01-01", "--balance", "1000"],
    ["contribute", "--member", "alice", "--amount", "20"],
    ["pay", "Power", "--date", "2026-11-12"],
    ["reconcile", "--balance", "1000", "--date", "2026-11-12"],
    ["bulletin", "--date", "2026-11-12"],
    ["forecast", "--date", "2026-11-12"],
    ["event", "add", "--title", "Party", "--start", "2031-06-01 18:00"],
    ["calendar", "sync", "--no-network"],
])
def test_each_command_logs_one_line(vault, argv, capsys):
    write_bill(vault)
    if argv[0] not in ("open",):
        opened(vault)
    if argv[0] == "calendar":
        (vault / "household.yaml").open("a").write(
            "timezone: America/Los_Angeles\nvdirsyncer_config: /dev/null\n")
        (vault / "Events" / ".ics").mkdir(parents=True, exist_ok=True)
    before = len(log_lines(vault))
    # config check requires the file to be a regular file; no-network never reads it
    cfgfile = vault / "vdir.conf"
    cfgfile.write_text("")
    (vault / "household.yaml").write_text(
        (vault / "household.yaml").read_text().replace("/dev/null", str(cfgfile)))
    assert run(vault, *argv) == 0
    lines = log_lines(vault)
    assert len(lines) == before + 1
    rec = lines[-1]
    assert rec["status"] == "ok" and rec["exit_code"] == 0
    expected = {"event": "event add", "calendar": "calendar sync"}.get(argv[0], argv[0])
    assert rec["command"] == expected
    assert len(rec["run_id"]) == 12 and rec["ts"][-6] in "+-"
    assert "func" not in rec["args"] and rec["args"]["vault"] == str(vault)


@requires_hledger
def test_pay_outcome_fields(vault):
    write_bill(vault)
    opened(vault)
    assert run(vault, "pay", "Power", "--date", "2026-11-12") == 0
    o = log_lines(vault)[-1]["outcome"]
    assert o["bill_title"] == "Power" and o["bill_stem"] == "power"
    assert o["amount"] == "50.00" and o["payer"] == "shared" and o["again"] is False
    assert o["new_goal_date"] == "2026-12-20"


@requires_hledger
def test_refused_pay_logged_as_refused(vault, capsys):
    write_bill(vault)
    opened(vault)
    assert run(vault, "pay", "Power", "--date", "2026-11-12") == 0
    assert run(vault, "pay", "Power", "--date", "2026-11-13") == 1
    rec = log_lines(vault)[-1]
    assert rec["status"] == "refused" and rec["exit_code"] == 1
    assert "already paid" in rec["message"]
    assert rec["outcome"]["bill_title"] == "Power"
    assert "already paid" in capsys.readouterr().err   # user-facing message unchanged


@requires_hledger
def test_reconcile_mismatch_logged(vault):
    opened(vault)
    assert run(vault, "reconcile", "--balance", "900", "--date", "2026-11-12") == 0
    o = log_lines(vault)[-1]["outcome"]
    assert o["matched"] is False and o["stated"] == "900.00" and o["ledger"] == "1000.00"
    assert o["resolved"] == 0


@requires_hledger
def test_bulletin_text_not_logged(vault):
    write_bill(vault, title="Secretive Water Co")
    opened(vault)
    assert run(vault, "bulletin", "--date", "2026-11-12", "--posted") == 0
    raw = (vault / "Logs" / "household.log").read_text()
    assert "Secretive" not in raw and "House bulletin" not in raw
    o = log_lines(vault)[-1]["outcome"]
    assert o["posted"] is True and o["counts"]["bills"] == 1


@requires_hledger
def test_log_is_append_only(vault):
    opened(vault)
    assert run(vault, "forecast", "--date", "2026-11-12") == 0
    first = (vault / "Logs" / "household.log").read_bytes()
    assert run(vault, "forecast", "--date", "2026-11-12") == 0
    second = (vault / "Logs" / "household.log").read_bytes()
    assert second.startswith(first) and second.count(b"\n") == 3   # open + 2 forecasts


@requires_hledger
def test_log_write_failure_does_not_change_exit_code(vault, capsys):
    (vault / "Logs" / "household.log").mkdir(parents=True)
    opened(vault)
    capsys.readouterr()
    assert run(vault, "forecast", "--date", "2026-11-12") == 0
    err = capsys.readouterr().err
    assert "warning: could not write Logs/household.log" in err
    # a failing command keeps its own exit code too
    assert run(vault, "pay", "Nonexistent") == 1


def test_error_for_unexpected_crash_is_logged(vault, monkeypatch):
    import household.__main__ as m
    monkeypatch.setattr(m, "cmd_forecast", lambda a: 1 / 0)
    # parser captured the original func; rebuild
    with pytest.raises(ZeroDivisionError):
        main(["forecast", "--vault", str(vault)])
    rec = log_lines(vault)[-1]
    assert rec["status"] == "error" and "ZeroDivisionError" in rec["message"]
    assert "Traceback" not in rec["message"]


def test_append_run_is_one_utf8_line(tmp_path):
    append_run(tmp_path, {"a": "é", "b": 1})
    assert (tmp_path / "Logs" / "household.log").read_text(encoding="utf-8") == \
        '{"a": "é", "b": 1}\n'


def test_event_add_outcome(vault):
    assert run(vault, "event", "add", "--title", "Party", "--start", "2031-06-01 18:00") == 0
    o = log_lines(vault)[-1]["outcome"]
    assert o["title"] == "Party" and o["uid"]


def test_init_logs_into_new_vault(tmp_path):
    target = tmp_path / "new"
    assert main(["init", "--vault", str(target)]) == 0
    rec = log_lines(target)[-1]
    assert rec["command"] == "init" and rec["outcome"]["target"] == str(target)


# ---- calendar ----

FAKE = """#!/bin/sh
# fake vdirsyncer: $FAKE_VDIR_FAIL_ON is the nth call (1-based) that fails
n=$(cat "$FAKE_VDIR_COUNT" 2>/dev/null || echo 0); n=$((n+1)); echo $n > "$FAKE_VDIR_COUNT"
if [ "$n" = "$FAKE_VDIR_FAIL_ON" ]; then echo "boom: remote said no" >&2; exit 7; fi
exit 0
"""


@pytest.fixture
def fake_vdir(vault, tmp_path, monkeypatch):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    exe = bin_dir / "vdirsyncer"
    exe.write_text(FAKE)
    exe.chmod(exe.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("PATH", f"{bin_dir}:{__import__('os').environ['PATH']}")
    monkeypatch.setenv("FAKE_VDIR_COUNT", str(tmp_path / "count"))
    conf = tmp_path / "vdirsyncer.conf"
    conf.write_text("SECRET_TOKEN_DO_NOT_LOG\n")
    with (vault / "household.yaml").open("a") as f:
        f.write(f"timezone: America/Los_Angeles\nvdirsyncer_config: {conf}\n")
    (vault / "Events" / ".ics").mkdir(parents=True, exist_ok=True)
    return vault


@requires_icalendar
@pytest.mark.parametrize("fail_on,phase", [("1", "pull"), ("2", "push")])
def test_calendar_sync_vdirsyncer_failure_logged(fake_vdir, monkeypatch, fail_on, phase):
    monkeypatch.setenv("FAKE_VDIR_FAIL_ON", fail_on)
    assert main(["calendar", "sync", "--vault", str(fake_vdir)]) == 1
    rec = log_lines(fake_vdir)[-1]
    o = rec["outcome"]
    assert rec["status"] == "error" and rec["exit_code"] == 1
    assert o["phase"] == phase and o["vdirsyncer_exit_code"] == 7
    assert "boom: remote said no" in o["vdirsyncer_stderr"]
    assert o["network"] is True and o["force"] is False
    assert "SECRET_TOKEN_DO_NOT_LOG" not in (fake_vdir / "Logs" / "household.log").read_text()


@requires_icalendar
def test_calendar_sync_success_records_report(fake_vdir, monkeypatch):
    monkeypatch.setenv("FAKE_VDIR_FAIL_ON", "0")
    assert main(["event", "add", "--title", "Party", "--start", "2031-06-01 18:00",
                 "--vault", str(fake_vdir)]) == 0
    assert main(["calendar", "sync", "--vault", str(fake_vdir)]) == 0
    o = log_lines(fake_vdir)[-1]["outcome"]
    assert o["network"] is True
    assert o["report"]["ics_written"] and "Party" in o["report"]["ics_written"][0]["title"]
    assert o["report"]["ics_written"][0]["uid"]


@requires_icalendar
def test_integrity_refusal_logs_missing_files(fake_vdir, monkeypatch):
    monkeypatch.setenv("FAKE_VDIR_FAIL_ON", "0")
    assert main(["event", "add", "--title", "Party", "--start", "2031-06-01 18:00",
                 "--vault", str(fake_vdir)]) == 0
    assert main(["calendar", "sync", "--no-network", "--vault", str(fake_vdir)]) == 0
    ics = next((fake_vdir / "Events" / ".ics").glob("*.ics"))
    name = ics.name
    ics.unlink()
    assert main(["calendar", "sync", "--no-network", "--vault", str(fake_vdir)]) == 1
    rec = log_lines(fake_vdir)[-1]
    assert rec["status"] == "refused"
    assert rec["outcome"]["missing_files"] == [name]


@requires_icalendar
def test_calendar_resolve_logged(fake_vdir, monkeypatch):
    monkeypatch.setenv("FAKE_VDIR_FAIL_ON", "0")
    v = str(fake_vdir)
    from household import calsync
    monkeypatch.setattr(calsync, "resolve", lambda *a: None)
    import household.__main__ as m
    monkeypatch.setattr(m, "calendar_resolve", lambda *a: None)
    assert main(["calendar", "resolve", "Party", "--keep", "note", "--vault", v]) == 0
    rec = log_lines(fake_vdir)[-1]
    assert rec["command"] == "calendar resolve"
    assert rec["outcome"] == {"event": "Party", "keep": "note"}


@requires_icalendar
def test_duplicate_titles_logged_with_correct_uids(fake_vdir, monkeypatch):
    monkeypatch.setenv("FAKE_VDIR_FAIL_ON", "0")
    v = str(fake_vdir)
    for start in ("2031-06-01 18:00", "2031-06-02 18:00"):
        assert main(["event", "add", "--title", "Party", "--start", start, "--vault", v]) == 0
    assert main(["calendar", "sync", "--no-network", "--vault", v]) == 0
    notes = sorted((fake_vdir / "Events").glob("party*.md"))
    assert len(notes) == 2
    import re
    target = next(p for p in notes if "2031-06-02" in p.read_text())
    uid = re.search(r"^uid: *(\S+)", target.read_text(), re.M).group(1)
    other = re.search(r"^uid: *(\S+)", next(p for p in notes if p != target).read_text(),
                      re.M).group(1)
    assert uid != other
    target.write_text(target.read_text().replace("18:00", "19:00"))
    assert main(["calendar", "sync", "--no-network", "--vault", v]) == 0
    written = log_lines(fake_vdir)[-1]["outcome"]["report"]["ics_written"]
    assert written == [{"title": "Party", "uid": uid}]


def test_surrogate_argv_does_not_change_exit_code(vault, capsys):
    bad = "bad\udcffbyte"
    code = main(["event", "add", "--title", bad, "--start", "2031-06-01 18:00",
                 "--vault", str(vault)])
    raw = (vault / "Logs" / "household.log").read_bytes()
    assert raw.endswith(b"\n") and raw.count(b"\n") == 1
    assert code in (0, 1)
    assert json.loads(raw)["exit_code"] == code


@requires_icalendar
def test_huge_stderr_is_capped(fake_vdir, monkeypatch, tmp_path):
    exe = tmp_path / "bin" / "vdirsyncer"
    exe.write_text(FAKE.replace('echo "boom: remote said no" >&2',
                                'python3 -c "import sys; sys.stderr.write(\'x\'*10000)"'))
    monkeypatch.setenv("FAKE_VDIR_FAIL_ON", "1")
    assert main(["calendar", "sync", "--vault", str(fake_vdir)]) == 1
    raw = (fake_vdir / "Logs" / "household.log").read_text()
    rec = json.loads(raw.splitlines()[-1])
    assert len(rec["message"]) <= 2000 and len(rec["outcome"]["vdirsyncer_stderr"]) <= 2000


def test_long_args_are_clipped(vault):
    assert main(["event", "add", "--title", "T", "--start", "2031-06-01 18:00",
                 "--description", "d" * 500, "--vault", str(vault)]) == 0
    d = log_lines(vault)[-1]["args"]["description"]
    assert len(d) < 230 and d.endswith("…(+300 chars)")
