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
