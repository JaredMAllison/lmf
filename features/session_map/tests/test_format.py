"""Task 1: the map file format. The assistant edits the body directly, so the
code must read hand-edited files without raising and must never disturb the body."""
from features.session_map.session_map import SECTIONS, new_map_text, parse_map, set_meta


def _blank():
    return new_map_text("2026-01-02-01", "2026-01-02 09:00", "A", None)


def test_template_round_trips():
    t = new_map_text("2026-01-02-01", "2026-01-02 09:00", "Test Assistant", "abc-123")
    m = parse_map(t)
    assert m.meta["map"] == "2026-01-02-01"
    assert m.meta["type"] == "session-map"
    assert m.meta["status"] == "open"
    assert m.meta["started"] == "2026-01-02 09:00"
    assert m.meta["author"] == "Test Assistant"
    assert m.meta["sessions"] == ["abc-123"]
    assert list(m.sections) == list(SECTIONS)
    assert all(v == [] for v in m.sections.values())


def test_template_without_session_has_empty_list():
    assert parse_map(_blank()).meta["sessions"] == []


def test_items_parsed_per_section():
    t = _blank().replace("## Open\n", "## Open\n- Ask the clinic (waits: business hours)\n")
    assert parse_map(t).sections["Open"] == ["Ask the clinic (waits: business hours)"]


def test_malformed_input_does_not_raise():
    m = parse_map("no frontmatter\r\n## Open\r\nstray line\r\n- item\r\n## Extra\r\n- x\r\n")
    assert m.meta.get("status", "open") == "open"
    assert m.sections["Open"] == ["stray line", "item"]
    assert m.sections["Done"] == []


def test_set_meta_preserves_body_bytes():
    t = _blank() + "\nfree text the assistant wrote\n"
    out = set_meta(t, "status", "closed")
    assert parse_map(out).meta["status"] == "closed"
    assert out.split("---", 2)[2] == t.split("---", 2)[2]


def test_set_meta_inserts_missing_key_and_list():
    t = _blank().replace("assistant: A\n", "")
    out = set_meta(t, "assistant", "B")
    assert parse_map(out).meta["assistant"] == "B"
    out = set_meta(out, "sessions", ["s1", "s2"])
    assert parse_map(out).meta["sessions"] == ["s1", "s2"]


def test_set_meta_on_crlf_file_edits_existing_frontmatter():
    t = _blank().replace("\n", "\r\n")
    out = set_meta(t, "status", "closed")
    assert out.count("status:") == 1
    assert parse_map(out).meta["status"] == "closed"
