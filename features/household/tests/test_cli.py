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
