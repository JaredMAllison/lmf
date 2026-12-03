"""Event notes: load, write, round-trip, and the config they depend on."""
from datetime import date, datetime

import pytest
import yaml

from household.__main__ import main
from household.config import ConfigError, load_config
from household.events import Event, EventError, load_events, new_uid, write_event

KEYS = {"type", "uid", "title", "start", "end", "all_day", "location",
        "description", "rrule", "status"}


def _event(**kw) -> Event:
    base = dict(path=None, uid=new_uid(), title="Trash day", start=date(2026, 3, 2), end=None,
                all_day=True, location="", description="", rrule="", status="confirmed",
                sync_conflict=False)
    base.update(kw)
    return Event(**base)


def _frontmatter(path) -> dict:
    from household.events import _split_frontmatter
    fm, _ = _split_frontmatter(path.read_text(encoding="utf-8"), path)
    return yaml.safe_load(fm)


def test_add_event_creates_note(vault, capsys):
    assert main(["event", "add", "--vault", str(vault), "--title", "House meeting",
                 "--start", "2026-03-05"]) == 0
    assert main(["event", "add", "--vault", str(vault), "--title", "Plumber",
                 "--start", "2026-03-06 09:30", "--end", "2026-03-06 10:30",
                 "--location", "Kitchen", "--rrule", "FREQ=WEEKLY"]) == 0
    events = {e.title: e for e in load_events(vault)}
    meeting, plumber = events["House meeting"], events["Plumber"]
    assert meeting.all_day and meeting.start == date(2026, 3, 5) and meeting.end is None
    assert not plumber.all_day
    assert plumber.start == datetime(2026, 3, 6, 9, 30)
    assert plumber.end == datetime(2026, 3, 6, 10, 30)
    assert plumber.location == "Kitchen" and plumber.rrule == "FREQ=WEEKLY"
    assert plumber.status == "confirmed" and plumber.uid.endswith("@household")
    assert meeting.path.parent.name == "Events"


def test_end_before_start_rejected(vault, capsys):
    rc = main(["event", "add", "--vault", str(vault), "--title", "Backwards",
               "--start", "2026-03-06 10:00", "--end", "2026-03-06 09:00"])
    assert rc == 1
    assert "end" in capsys.readouterr().err
    assert load_events(vault) == []


def test_load_rejects_bad_notes_naming_the_file(vault):
    bad = vault / "Events" / "bad.md"
    bad.write_text("---\ntype: event\nuid: x@household\ntitle: T\nstart: not-a-date\n---\n")
    with pytest.raises(EventError, match="bad.md"):
        load_events(vault)
    bad.write_text("---\ntype: event\nuid: x@household\ntitle: T\nstart: 2026-03-01\n"
                   "status: maybe\n---\n")
    with pytest.raises(EventError, match="bad.md"):
        load_events(vault)
    bad.write_text("---\ntype: event\ntitle: T\nstart: 2026-03-01\n---\n")
    with pytest.raises(EventError, match="uid"):
        load_events(vault)


def test_underscore_and_dot_files_skipped(vault):
    assert load_events(vault) == []  # the template ships _event-template.md


def test_unknown_timezone_rejected(vault):
    y = vault / "household.yaml"
    y.write_text(y.read_text() + "timezone: Mars/Olympus_Mons\n")
    with pytest.raises(ConfigError, match="timezone"):
        load_config(vault)


def test_timezone_and_vdirsyncer_config_optional_and_loaded(vault):
    assert load_config(vault).timezone is None
    assert load_config(vault).vdirsyncer_config is None
    y = vault / "household.yaml"
    y.write_text(y.read_text() + "timezone: America/Los_Angeles\n"
                 "vdirsyncer_config: vdirsyncer.conf\n")
    cfg = load_config(vault)
    assert cfg.timezone == "America/Los_Angeles"
    assert cfg.vdirsyncer_config == "vdirsyncer.conf"


def test_rewrite_preserves_body(vault):
    path = write_event(vault, _event(title="Original"))
    body = "\nHand-written notes.\n\n---\nnot frontmatter: still body\r\n  trailing  \n"
    text = path.read_text(encoding="utf-8")
    head = text.split("---\n")[1]
    path.write_bytes(("---\n" + head + "---\n" + body).encode("utf-8"))
    ev = load_events(vault)[0]
    ev.title = "Renamed"
    ev.sync_conflict = True
    write_event(vault, ev)
    out = path.read_bytes().decode("utf-8")
    assert out.endswith("---\n" + body)
    again = load_events(vault)[0]
    assert again.title == "Renamed" and again.sync_conflict is True
    assert path.name == "original.md"  # a retitle does not rename the file


@pytest.mark.parametrize("title", ["a\nb", "x: y", "---", 'say "hi"', "# not a heading", "- dash"])
def test_hostile_title_round_trips(vault, title):
    path = write_event(vault, _event(title=title, location="a: b\n---\nc", description="- x"))
    fm = _frontmatter(path)
    assert set(fm) == KEYS
    (loaded,) = load_events(vault)
    assert loaded.title == title
    assert loaded.location == "a: b\n---\nc" and loaded.description == "- x"


def test_slug_deduplicated(vault):
    a = write_event(vault, _event(title="Same"))
    b = write_event(vault, _event(title="Same"))
    c = write_event(vault, _event(title="Same"))
    assert [p.name for p in (a, b, c)] == ["same.md", "same-2.md", "same-3.md"]


def test_nel_round_trips(vault):
    title, desc = "a\x85b c", "x y\x85"
    path = write_event(vault, _event(title=title, description=desc))
    (loaded,) = load_events(vault)
    assert loaded.title == title and loaded.description == desc
    path.unlink()
    path = write_event(vault, _event(title="Café ☕"))
    assert "Café ☕" in path.read_text(encoding="utf-8")


def test_event_title_allows_semicolon_and_leading_year(vault):
    for t in ("Mom; Dad dinner", "2026 planning"):
        assert main(["event", "add", "--vault", str(vault), "--title", t,
                     "--start", "2026-03-05"]) == 0
    assert {e.title for e in load_events(vault)} == {"Mom; Dad dinner", "2026 planning"}


def test_event_text_limits(vault, capsys):
    base = ["event", "add", "--vault", str(vault), "--start", "2026-03-05"]
    assert main(base + ["--title", "x" * 201]) == 1
    assert main(base + ["--title", "a\nb"]) == 1
    assert main(base + ["--title", "ok", "--location", "a\nb"]) == 1
    assert main(base + ["--title", "ok", "--description", "x" * 4001]) == 1
    assert main(base + ["--title", "ok", "--description", "a\x00b"]) == 1
    assert main(base + ["--title", "x" * 200, "--description", "l1\n\tl2"]) == 0
    assert "must not be empty" not in capsys.readouterr().out
    (e,) = load_events(vault)
    assert e.description == "l1\n\tl2"


def test_bad_rrule_rejected(vault, capsys):
    assert main(["event", "add", "--vault", str(vault), "--title", "T",
                 "--start", "2026-03-05", "--rrule", "FREQ=SOMETIMES"]) == 1
    assert "rrule" in capsys.readouterr().err
    assert load_events(vault) == []
    bad = vault / "Events" / "bad.md"
    bad.write_text("---\ntype: event\nuid: x@household\ntitle: T\nstart: 2026-03-01\n"
                   "rrule: FREQ=SOMETIMES\n---\n")
    with pytest.raises(EventError, match="bad.md"):
        load_events(vault)
