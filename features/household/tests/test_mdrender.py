from household.mdrender import render, slugify, split_sections


def test_slugify():
    assert slugify("For everyone") == "for-everyone"
    assert slugify("  A -- B!! ") == "a-b"


def test_headings_get_slug_ids():
    assert '<h2 id="for-everyone">For everyone</h2>' in render("## For everyone\n")


def test_duplicate_headings_get_suffix():
    out = render("## Notes\n\n## Notes\n")
    assert 'id="notes"' in out and 'id="notes-2"' in out


def test_shared_used_ids_across_calls():
    used: set[str] = set()
    a = render("## Notes\n", used)
    b = render("## Notes\n", used)
    assert 'id="notes"' in a
    assert 'id="notes-2"' in b


def test_fresh_set_per_call_when_none():
    assert 'id="notes"' in render("## Notes\n")
    assert 'id="notes"' in render("## Notes\n")


def test_steps_get_section_anchors():
    out = render("## Steps\n1. a\n2. b\n")
    assert 'id="steps-1"' in out and 'id="steps-2"' in out
    assert 'class="steplink" href="#steps-1"' in out


def test_step_numbers_continue_within_section():
    out = render("## Steps\n1. a\n\npara\n\n1. b\n\nmore\n\n1. c\n")
    assert 'id="steps-1"' in out and 'id="steps-2"' in out and 'id="steps-3"' in out


def test_steps_before_first_heading_use_top():
    assert 'id="top-1"' in render("1. a\n")


def test_step_id_collision_with_shared_set():
    used: set[str] = set()
    render("## Steps\n1. a\n", used)
    out = render("## Steps\n1. a\n", used)
    assert 'id="steps-2"' in out and 'id="steps-2-1"' in out


def test_escapes_html():
    out = render("<script>x</script>")
    assert "&lt;script&gt;" in out and "<script>" not in out


def test_unknown_construct_is_kept_as_text():
    out = render("> quote\n\n<div>\n")
    assert "&gt; quote" in out and "&lt;div&gt;" in out


def test_inline_bold_italic_code():
    out = render("**b** and *i* and `<c>`")
    assert "<strong>b</strong>" in out
    assert "<em>i</em>" in out
    assert "<code>&lt;c&gt;</code>" in out


def test_code_block_is_escaped_pre():
    out = render("```\n<b>x</b> **no**\n```\n")
    assert "<pre><code>" in out and "&lt;b&gt;" in out and "<strong>" not in out


def test_unordered_list():
    out = render("- a\n- b\n")
    assert "<ul>" in out and "<li>a</li>" in out


def test_table():
    out = render("| a | b |\n|---|---|\n| 1 | 2 |\n")
    assert "<table>" in out and "<th>a</th>" in out and "<td>1</td>" in out


def test_vault_path_links_become_reader_links():
    out = render("[x](SOPs/calendar.md#steps-2)")
    assert 'href="/sop/calendar#steps-2"' in out


def test_vault_path_link_without_anchor():
    assert 'href="/sop/calendar"' in render("[x](SOPs/calendar.md)")


def test_http_links_kept_other_schemes_text():
    assert 'href="https://example.com/a"' in render("[x](https://example.com/a)")
    for bad in ("javascript:alert(1)", "data:text/html,x", "../etc/passwd", "SOPs/../x.md"):
        out = render(f"[x]({bad})")
        assert "href" not in out
        assert "x" in out


def test_attribute_injection_is_escaped():
    out = render('[x](https://e.com/"onmouseover="alert(1))')
    assert '"onmouseover' not in out


def test_fragment_link():
    assert 'href="#steps-1"' in render("[x](#steps-1)")


def test_split_sections():
    md = "intro\n\n## One\na\n\n## Two\nb\n"
    assert split_sections(md) == [
        (None, "intro\n\n"),
        ("One", "## One\na\n\n"),
        ("Two", "## Two\nb\n"),
    ]


def test_split_sections_ignores_fenced_heading():
    md = "## One\n```\n## not\n```\n"
    assert [h for h, _ in split_sections(md)] == ["One"]


# --- autolinked SOP citations -------------------------------------------------

def test_bare_sop_path_is_autolinked():
    out = render("See SOPs/calendar.md for details.")
    assert '<a href="/sop/calendar">SOPs/calendar.md</a>' in out


def test_bare_sop_path_with_anchor_is_autolinked():
    out = render("Jump to SOPs/other.md#steps-3 now.")
    assert '<a href="/sop/other#steps-3">SOPs/other.md#steps-3</a>' in out


def test_sop_path_at_sentence_end_links_without_the_period():
    out = render("Read SOPs/calendar.md.")
    assert '<a href="/sop/calendar">SOPs/calendar.md</a>.' in out


def test_code_span_that_is_only_a_sop_path_links_around_code():
    out = render("See `SOPs/calendar.md` and `SOPs/a.md#steps-1`.")
    assert '<a href="/sop/calendar"><code>SOPs/calendar.md</code></a>' in out
    assert '<a href="/sop/a#steps-1"><code>SOPs/a.md#steps-1</code></a>' in out


def test_code_span_with_other_content_is_not_linked():
    out = render("Run `cat SOPs/calendar.md` first.")
    assert "<a " not in out and "<code>cat SOPs/calendar.md</code>" in out


def test_no_autolink_inside_fenced_code():
    out = render("```\nSOPs/calendar.md\n```")
    assert "<a " not in out


def test_no_autolink_inside_existing_markdown_link_label():
    out = render("[the SOPs/calendar.md page](SOPs/calendar.md)")
    assert out.count("<a ") == 1
    assert '<a href="/sop/calendar">the SOPs/calendar.md page</a>' in out


def test_no_autolink_when_embedded_in_longer_tokens():
    for text in ("x/SOPs/a.md", "SOPs/a.mdx", "fooSOPs/a.md", "../SOPs/a.md"):
        assert "<a " not in render(text), text


def test_placeholder_with_angle_brackets_is_not_linked_and_stays_escaped():
    out = render("Write SOPs/<name>.md#steps-3 and `SOPs/<name>.md`.")
    assert "<a " not in out
    assert "SOPs/&lt;name&gt;.md" in out and "<name>" not in out


def test_tables_are_wrapped_for_horizontal_scroll():
    out = render("| a | b |\n| --- | --- |\n| 1 | 2 |\n")
    assert out.startswith('<div class="tablewrap"><table>')
    assert out.endswith("</table></div>")
