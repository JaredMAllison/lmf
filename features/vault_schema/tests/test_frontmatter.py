import datetime
from features.vault_schema.frontmatter import parse_frontmatter, extract_links


def test_parses_mapping():
    fm, err = parse_frontmatter("---\ntype: task\ncreated: 2026-01-01\n---\nbody\n")
    assert err is None
    assert fm == {"type": "task", "created": datetime.date(2026, 1, 1)}


def test_no_frontmatter_is_none_without_error():
    assert parse_frontmatter("# Just a heading\n") == (None, None)


def test_empty_block_is_empty_mapping():
    # Review focus 3: '---' directly followed by '---'
    assert parse_frontmatter("---\n---\nbody\n") == ({}, None)


def test_crlf_and_bom_are_tolerated():
    # Review focus 2
    fm, err = parse_frontmatter("﻿---\r\ntype: task\r\n---\r\nbody\r\n")
    assert err is None
    assert fm == {"type": "task"}


def test_unterminated_block_is_error():
    fm, err = parse_frontmatter("---\ntype: task\nno closing fence\n")
    assert fm is None
    assert err == "unterminated frontmatter"


def test_yaml_error_is_reported_not_raised():
    fm, err = parse_frontmatter("---\ntitle: [unclosed\n---\n")
    assert fm is None
    assert err.startswith("yaml error:")


def test_non_mapping_is_error():
    fm, err = parse_frontmatter("---\n- a\n- b\n---\n")
    assert fm is None
    assert err == "frontmatter not a mapping"


def test_keys_are_strings():
    fm, _ = parse_frontmatter("---\n2026: year\n---\n")
    assert fm == {"2026": "year"}


def test_extract_links_strips_heading_and_alias():
    assert extract_links("see [[Note#Part|shown]] and [[Other]]") == ["Note", "Other"]


def test_extract_links_walks_lists_and_embeds():
    assert extract_links(["[[a]]", ["![[pic.png]]"], 3, None]) == ["a", "pic.png"]


def test_extract_links_non_string_is_empty():
    assert extract_links(42) == []


def test_impossible_date_is_parse_error_not_crash():
    # Final review Critical 1: PyYAML raises ValueError, not YAMLError.
    fm, err = parse_frontmatter("---\ndue: 2026-02-30\n---\n")
    assert fm is None
    assert err.startswith("yaml error:")
