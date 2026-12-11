"""The sweep leaves linked lines with their notes (operator, 2026-12-11).
A line that wikilinks a note that exists has a home; an unresolved link does
not, so that line is still swept. Without --vault, nothing changes."""
from datetime import datetime

from features.session_map.session_map import (
    create_next, is_linked, link_resolver, list_open, main, open_items, sweep,
)

DAY = datetime(2026, 1, 2, 9, 0)
NIGHT = datetime(2026, 1, 2, 22, 0)


def _vault(tmp_path):
    v = tmp_path / "vault"
    (v / "Tasks").mkdir(parents=True)
    (v / "Private").mkdir()
    (v / ".git").mkdir()
    (v / "Tasks" / "clean-gutter.md").write_text("- [ ] x\n")
    (v / "Private" / "secret.md").write_text("x")
    (v / ".git" / "hidden.md").write_text("x")
    maps = v / "System" / "SessionMaps"
    p = create_next(maps, DAY, "A", None)
    t = p.read_text()
    t = t.replace("## Open\n", "## Open\n- Gutter: [[clean-gutter]]\n- Loose thought\n- Typo link [[clean-gutterr]]\n")
    t = t.replace("## Parked\n", "## Parked\n- Picture ![[clean-gutter]]\n- Aliased [[Tasks/clean-gutter|the gutter]]\n")
    p.write_text(t)
    return v, maps


def test_resolver_exact_stem_and_hidden(tmp_path):
    v, _ = _vault(tmp_path)
    r = link_resolver(v)
    assert r("Tasks/clean-gutter") == "Tasks/clean-gutter"
    assert r("CLEAN-GUTTER") == "Tasks/clean-gutter"
    assert r("clean-gutter.md") == "Tasks/clean-gutter"
    assert r("secret") is None and r("hidden") is None and r("nope") is None


def test_is_linked_ignores_embeds_and_unresolved(tmp_path):
    v, _ = _vault(tmp_path)
    r = link_resolver(v)
    assert is_linked("see [[clean-gutter#Part]]", r)
    assert not is_linked("![[clean-gutter]]", r)
    assert not is_linked("[[clean-gutterr]]", r)
    assert not is_linked("no links", r)


def test_items_leave_out_linked_lines_only_with_vault(tmp_path):
    v, maps = _vault(tmp_path)
    assert [i.text for i in open_items(maps, v)] == [
        "Loose thought", "Typo link [[clean-gutterr]]", "Picture ![[clean-gutter]]"]
    assert len(open_items(maps)) == 5  # no vault: every line, as before


def test_sweep_with_vault_keeps_linked_lines_out_and_still_closes(tmp_path):
    v, maps = _vault(tmp_path)
    inbox = v / "Inbox.md"
    inbox.write_text("")
    assert sweep(maps, inbox, NIGHT, skip=set(), vault=v) == 3
    text = inbox.read_text()
    assert "Gutter: [[clean-gutter]]" not in text and "Aliased" not in text
    assert "Loose thought" in text and "Typo link" in text and "Picture" in text
    assert list_open(maps) == []


def test_cli_items_and_sweep_take_vault(tmp_path, capsys):
    v, maps = _vault(tmp_path)
    assert main(["--dir", str(maps), "--now", "2026-01-02 22:00", "items", "--vault", str(v)]) == 0
    out = capsys.readouterr().out
    assert "Loose thought" in out and "Gutter: [[clean-gutter]]" not in out
    fp = out.strip().rsplit("fingerprint: ", 1)[1]
    inbox = v / "Inbox.md"
    assert main(["--dir", str(maps), "--now", "2026-01-02 22:00", "sweep", "--inbox", str(inbox),
                 "--expect", fp, "--vault", str(v)]) == 0
    assert "swept 3 lines" in capsys.readouterr().out
