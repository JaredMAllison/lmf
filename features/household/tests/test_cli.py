import subprocess
import sys
from pathlib import Path

import pytest

from household.config import ConfigError, load_config
from tests.conftest import FEATURE_ROOT, requires_hledger


def run_cli(*args):
    return subprocess.run(
        [sys.executable, "-m", "household", *args],
        cwd=FEATURE_ROOT, capture_output=True, text=True,
    )


def test_init_creates_vault(tmp_path):
    target = tmp_path / "new"
    r = run_cli("init", "--vault", str(target))
    assert r.returncode == 0, r.stderr
    for p in ["VAULT.md", "household.yaml", "Ledger/house.journal", "Bills",
              "SOPs/house-finances.md", "Skills/record-payment.md", "Moot", "Events"]:
        assert (target / p).exists(), p


def test_init_refuses_nonempty_dir(tmp_path):
    (tmp_path / "keep.txt").write_text("x")
    r = run_cli("init", "--vault", str(tmp_path))
    assert r.returncode != 0
    assert sorted(p.name for p in tmp_path.iterdir()) == ["keep.txt"]


def test_load_config_reads_fixture(vault):
    cfg = load_config(vault)
    assert cfg.members == ["alice", "bob", "carol"]
    assert cfg.seat_holder == "alice"
    assert cfg.shared_account == "assets:shared-checking"


def _write(vault, text):
    (vault / "household.yaml").write_text(text)


def test_config_rejects_unknown_seat_holder(vault):
    _write(vault, "members: [alice]\nseat_holder: bob\ncategories: [rent]\n")
    with pytest.raises(ConfigError):
        load_config(vault)


def test_config_rejects_bad_member_name(vault):
    _write(vault, 'members: ["Alice Smith"]\nseat_holder: "Alice Smith"\ncategories: [rent]\n')
    with pytest.raises(ConfigError):
        load_config(vault)


def test_config_rejects_missing_file_and_empty_members(vault):
    _write(vault, "members: []\nseat_holder: alice\ncategories: []\n")
    with pytest.raises(ConfigError):
        load_config(vault)
    (vault / "household.yaml").unlink()
    with pytest.raises(ConfigError):
        load_config(vault)


@requires_hledger
def test_template_journal_checks(vault):
    r = subprocess.run(["hledger", "-f", str(vault / "Ledger/house.journal"), "check"],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def test_config_rejects_bad_category(vault):
    for bad in ('"a b"', '"x;y"'):
        _write(vault, f"members: [alice]\nseat_holder: alice\ncategories: [{bad}]\n")
        with pytest.raises(ConfigError):
            load_config(vault)


def test_config_rejects_duplicate_member(vault):
    _write(vault, "members: [alice, alice]\nseat_holder: alice\ncategories: [rent]\n")
    with pytest.raises(ConfigError):
        load_config(vault)


@requires_hledger
def test_open_once_only(vault):
    r = run_cli("open", "--vault", str(vault), "--date", "2026-01-01", "--balance", "$500")
    assert r.returncode == 0, r.stderr
    j = (vault / "Ledger/house.journal").read_bytes()
    r = run_cli("open", "--vault", str(vault), "--date", "2026-01-02", "--balance", "10")
    assert r.returncode != 0
    assert (vault / "Ledger/house.journal").read_bytes() == j


@requires_hledger
def test_contribute_unknown_member_refused(vault):
    j = (vault / "Ledger/house.journal").read_bytes()
    r = run_cli("contribute", "--vault", str(vault), "--member", "mallory", "--amount", "5")
    assert r.returncode != 0
    assert (vault / "Ledger/house.journal").read_bytes() == j


@requires_hledger
def test_contribute_records(vault):
    r = run_cli("contribute", "--vault", str(vault), "--member", "bob", "--amount", "$25", "--date", "2026-01-03")
    assert r.returncode == 0, r.stderr
    assert "equity:members:bob" in (vault / "Ledger/house.journal").read_text()


def test_config_rejects_trailing_newline_member(vault):
    _write(vault, 'members: ["alice\\n"]\nseat_holder: "alice\\n"\ncategories: [rent]\n')
    with pytest.raises(ConfigError):
        load_config(vault)


def test_config_rejects_trailing_newline_category(vault):
    _write(vault, 'members: [alice]\nseat_holder: alice\ncategories: ["rent\\n"]\n')
    with pytest.raises(ConfigError):
        load_config(vault)


def test_config_rejects_duplicate_category(vault):
    _write(vault, "members: [alice]\nseat_holder: alice\ncategories: [rent, rent]\n")
    with pytest.raises(ConfigError):
        load_config(vault)


def test_every_command_has_a_skill():
    """Each CLI subcommand must be documented in a template skill, so a dispatched model can find it."""
    from household.__main__ import build_parser
    sub = next(a for a in build_parser()._actions if getattr(a, "choices", None))
    skills = "\n".join(p.read_text() for p in (FEATURE_ROOT / "template" / "Skills").glob("*.md"))
    missing = [c for c in sub.choices if f"python -m household {c} " not in skills]
    assert not missing, f"commands with no skill: {missing}"


@pytest.mark.parametrize("acct", ["Assets:Shared", "assets::x", "assets:shared checking", "assets:x\n"])
def test_config_rejects_bad_shared_account(vault, acct):
    from household.config import ConfigError, load_config
    y = vault / "household.yaml"
    y.write_text(y.read_text().replace("shared_account: assets:shared-checking",
                                       f"shared_account: {acct!r}"))
    with pytest.raises(ConfigError, match="shared_account"):
        load_config(vault)


ASCII_ENV = {"PYTHONUTF8": "0", "PYTHONCOERCECLOCALE": "0", "LC_ALL": "C"}


def _run_ascii(code, *argv):
    import os
    return subprocess.run([sys.executable, "-c", code, *argv], cwd=FEATURE_ROOT,
                          capture_output=True, text=True, env=dict(os.environ, **ASCII_ENV))


def test_config_reads_utf8_under_ascii_locale(vault):
    # household.yaml is UTF-8 regardless of the caller's locale.
    y = vault / "household.yaml"
    y.write_text("# Café household\n" + y.read_text(), encoding="utf-8")
    r = _run_ascii("import sys; from household.config import load_config; "
                   "print(load_config(sys.argv[1]).members)", str(vault))
    assert r.returncode == 0, r.stderr
    assert "alice" in r.stdout


@requires_hledger
def test_journal_io_is_utf8_under_ascii_locale(vault):
    # The CLI's own read and write of the journal are UTF-8 regardless of locale. (hledger
    # itself still decodes by locale; that is outside the CLI and noted in the fix report.)
    j = vault / "Ledger" / "house.journal"
    j.write_text(j.read_text() + "; Café\n", encoding="utf-8")
    r = _run_ascii(
        "import sys; from datetime import date; from decimal import Decimal\n"
        "from household.journal import JournalError, Posting, Transaction, append_transactions\n"
        "try:\n"
        "    append_transactions(sys.argv[1], [Transaction(date(2026, 1, 1), 'Opening balance', "
        "[Posting('assets:shared-checking', Decimal('1.00')), Posting('equity:opening')])])\n"
        "except JournalError as e:\n"
        "    print('journal-error', e)\n", str(j))
    assert r.returncode == 0, r.stderr
    assert "Unicode" not in r.stderr + r.stdout
    assert "; Café\n" in j.read_text(encoding="utf-8")


def test_calendar_sop_exists_and_forbids_force_delete():
    sop = (FEATURE_ROOT / "template" / "SOPs" / "calendar.md").read_text()
    assert "--force-delete" in sop
    for line in sop.splitlines():
        if "--force-delete" in line:
            assert "never" in line.lower(), f"--force-delete must only appear as a warning: {line!r}"


def test_calendar_sop_states_restore_rule_without_overclaiming():
    """M1: the SOP must not promise every old copy is caught (only what SEQUENCE or
    LAST-MODIFIED reveals is), and must say what to do with no commit to restore from."""
    sop = (FEATURE_ROOT / "template" / "SOPs" / "calendar.md").read_text()
    assert "is never taken over the note" not in sop
    assert "restore only from a commit made after the last sync" in sop
    assert "No commit to restore from: stop the timer and ask the maintainer." in sop


BLOCK_CALENDAR_LIBS = (
    "import sys\n"
    "sys.modules['icalendar'] = None\n"      # None in sys.modules makes `import` fail
    "sys.modules['dateutil'] = None\n"
    "sys.path.insert(0, sys.argv.pop(1))\n"
    "from household.__main__ import main\n"
    "sys.exit(main(sys.argv[1:]))\n")


def run_without_calendar_libs(*argv):
    return subprocess.run([sys.executable, "-c", BLOCK_CALENDAR_LIBS, str(FEATURE_ROOT), *argv],
                          capture_output=True, text=True, timeout=60)


@requires_hledger
def test_money_commands_work_without_calendar_libraries(vault):
    """I3: Plan 1 (money) must not need python3-icalendar or dateutil. A vault without a
    timezone never touches calendar code."""
    v = str(vault)
    r = run_without_calendar_libs("contribute", "--member", "alice", "--amount", "10",
                                  "--vault", v)
    assert r.returncode == 0, r.stderr
    r = run_without_calendar_libs("bulletin", "--vault", v)
    assert r.returncode == 0, r.stderr
    assert "House bulletin" in r.stdout
    # control: the block is real, the calendar side does need the libraries
    r = run_without_calendar_libs("event", "add", "--title", "X", "--start", "2031-06-01",
                                  "--vault", v)
    assert r.returncode != 0 and ("icalendar" in r.stderr or "dateutil" in r.stderr)


def test_calendar_commands_without_libraries_refuse_in_one_line(vault):
    """M4: `calendar sync` / `calendar resolve` without python3-icalendar or dateutil print
    one line naming the missing packages, exit 1 and log a refusal. No traceback."""
    import json
    v = str(vault)
    for argv in (["calendar", "sync"], ["calendar", "resolve", "X", "--keep", "note"]):
        r = run_without_calendar_libs(*argv, "--vault", v)
        assert r.returncode == 1, r.stderr
        assert "Traceback" not in r.stderr
        assert len(r.stderr.strip().splitlines()) == 1, r.stderr
        assert "python3-icalendar" in r.stderr and "python3-dateutil" in r.stderr
        rec = json.loads((vault / "Logs" / "household.log").read_text().splitlines()[-1])
        assert rec["status"] == "refused" and rec["exit_code"] == 1


def test_template_gitignore_keeps_machine_state_out_of_git(tmp_path):
    """I4: the sync state and pulled-deletions marker are machine-local bookkeeping."""
    lines = (FEATURE_ROOT / "template" / ".gitignore").read_text().splitlines()
    for name in ("Events/.sync-state.json", "Events/.pulled-deletions.json",
                 "Events/.sync.lock"):
        assert name in lines
    from household.__main__ import main
    assert main(["init", "--vault", str(tmp_path / "v")]) == 0
    assert (tmp_path / "v" / ".gitignore").is_file()


MOOT_SECTIONS = ["Members Present", "Minutes", "Resolutions", "Reminders",
                 "Plenary", "Outputs & Next Steps"]


def test_moot_template_has_house_sections_in_order():
    text = (FEATURE_ROOT / "template" / "Moot" / "_moot-template.md").read_text()
    heads = [l[3:].strip() for l in text.splitlines() if l.startswith("## ")]
    assert heads == MOOT_SECTIONS
    front = text.split("---")[1]
    for key in ["title:", "type:", "date:", "source:", "tags:"]:
        assert key in front, key
    assert "verbatim" in text.lower()


def test_moot_template_name_marks_it_as_a_template():
    names = [p.name for p in (FEATURE_ROOT / "template" / "Moot").glob("*.md")]
    assert names == ["_moot-template.md"]


def test_init_handles_path_with_space(tmp_path):
    target = tmp_path / "Pax Keep"
    r = run_cli("init", "--vault", str(target))
    assert r.returncode == 0, r.stderr
    assert (target / "Moot" / "_moot-template.md").exists()
