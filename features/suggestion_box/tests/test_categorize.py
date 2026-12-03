from pathlib import Path
from features.suggestion_box.categorize import categorize


def test_directory_paths_categorize_by_prefix(tmp_path: Path):
    assert categorize("Projects/lmf.md", tmp_path) == "Projects"
    assert categorize("Tasks/shower.md", tmp_path) == "Tasks"
    assert categorize("Insights/priority-stack.md", tmp_path) == "Insights"
    assert categorize("Daily/2026-08-01.md", tmp_path) == "Daily"
    assert categorize("System/Memory/feedback_x.md", tmp_path) == "Memories"
    assert categorize("System/Users/jared/JARED.md", tmp_path) == "Operator Files"


def test_roadmap_suffix_beats_projects_prefix(tmp_path: Path):
    """Roadmaps are their own lens even though they live under Projects/."""
    assert categorize("Projects/lmf-roadmap.md", tmp_path) == "Roadmaps"


def test_decisions_default_to_adrs(tmp_path: Path):
    assert categorize("Decisions/ttf-adr-006-float-height.md", tmp_path) == "ADRs"


def test_lens_frontmatter_overrides_path(tmp_path: Path):
    """Spec §6.6: Decisions/ holds both service and project content, so path
    alone gets it wrong exactly where the distinction matters most."""
    d = tmp_path / "Decisions"
    d.mkdir()
    (d / "marlin-adr-002-one-task-at-a-time.md").write_text(
        "---\ntitle: x\nlens: Operator Files\n---\nbody\n", encoding="utf-8")
    assert categorize("Decisions/marlin-adr-002-one-task-at-a-time.md", tmp_path) == "Operator Files"


def test_missing_file_falls_back_to_path_rule(tmp_path: Path):
    """A deleted or unreadable file must not raise — the census keeps rendering."""
    assert categorize("Decisions/gone.md", tmp_path) == "ADRs"


def test_unknown_path_is_other(tmp_path: Path):
    assert categorize("random/thing.md", tmp_path) == "Other"


def test_non_utf8_file_falls_back_to_path_rule(tmp_path: Path):
    """Non-UTF-8 bytes must not raise; panel keeps rendering."""
    d = tmp_path / "Decisions"
    d.mkdir()
    # Write raw bytes that are invalid UTF-8 in the frontmatter
    with open(d / "bad-encoding.md", "wb") as f:
        f.write(b'---\ntitle: \xff\xfe invalid bytes\nlens: ADRs\n---\nbody\n')
    # Should fall back to path rule (Decisions/ → ADRs), not raise
    result = categorize("Decisions/bad-encoding.md", tmp_path)
    assert result == "ADRs"
    assert result in ("Projects", "Tasks", "Roadmaps", "ADRs", "Memories",
                      "Operator Files", "Insights", "Daily", "Other")


def test_unrecognized_lens_value_falls_back_to_path_rule(tmp_path: Path):
    """An invalid lens: value must be ignored, not trusted."""
    d = tmp_path / "Decisions"
    d.mkdir()
    (d / "bad-lens.md").write_text(
        "---\ntitle: x\nlens: Nonsense\n---\nbody\n", encoding="utf-8")
    # Should ignore the invalid lens: and use path rule
    result = categorize("Decisions/bad-lens.md", tmp_path)
    assert result == "ADRs"
    assert result in ("Projects", "Tasks", "Roadmaps", "ADRs", "Memories",
                      "Operator Files", "Insights", "Daily", "Other")


def test_no_closing_frontmatter_delimiter_falls_back_to_path_rule(tmp_path: Path):
    """A frontmatter block with no closing --- within 40 lines must fall back."""
    d = tmp_path / "Decisions"
    d.mkdir()
    # Write frontmatter that never closes (more than 40 lines without ---)
    (d / "no-close.md").write_text(
        "---\ntitle: x\n" + "line: data\n" * 50, encoding="utf-8")
    # Should fall back to path rule (Decisions/ → ADRs)
    result = categorize("Decisions/no-close.md", tmp_path)
    assert result == "ADRs"
    assert result in ("Projects", "Tasks", "Roadmaps", "ADRs", "Memories",
                      "Operator Files", "Insights", "Daily", "Other")


def test_lens_in_body_after_frontmatter_close_is_ignored(tmp_path: Path):
    """A lens: key in the body (after closing ---) must be ignored."""
    d = tmp_path / "Decisions"
    d.mkdir()
    (d / "body-lens.md").write_text(
        "---\ntitle: x\n---\nlens: Nonsense\nbody content\n", encoding="utf-8")
    # Should ignore the lens: in the body and use path rule
    result = categorize("Decisions/body-lens.md", tmp_path)
    assert result == "ADRs"
    assert result in ("Projects", "Tasks", "Roadmaps", "ADRs", "Memories",
                      "Operator Files", "Insights", "Daily", "Other")
