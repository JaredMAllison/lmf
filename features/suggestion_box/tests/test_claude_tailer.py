import json
from pathlib import Path

from features.suggestion_box.adapters.claude_tailer import parse_line, tail
from features.suggestion_box.models import Touch


def line(**kw):
    return json.dumps(kw)


def test_user_text_content_becomes_turnevent():
    ev = parse_line(line(type="user", sessionId="s1", timestamp="2026-08-01T10:00:00Z",
                         message={"role": "user", "content": "what about the cockpit"}))
    assert ev.role == "user"
    assert ev.agent == "claude"
    assert "cockpit" in ev.text


def test_assistant_blocks_are_flattened_to_text():
    ev = parse_line(line(type="assistant", sessionId="s1", timestamp="t",
                         message={"content": [
                             {"type": "thinking", "thinking": "hidden reasoning"},
                             {"type": "text", "text": "the visible answer"}]}))
    assert "visible answer" in ev.text
    assert "hidden reasoning" not in ev.text  # thinking is not conversation


def test_tool_use_with_file_path_records_tool_touch():
    ev = parse_line(line(type="assistant", sessionId="s1", timestamp="t",
                         message={"content": [
                             {"type": "tool_use", "name": "Read",
                              "input": {"file_path": "/vault/Projects/lmf.md"}}]}))
    assert any(t.kind == "tool" and t.path.endswith("Projects/lmf.md") for t in ev.touches)


def test_assistant_prose_naming_a_path_records_cited_touch():
    ev = parse_line(line(type="assistant", sessionId="s1", timestamp="t",
                         message={"content": [
                             {"type": "text", "text": "see Insights/priority-stack.md for this"}]}))
    assert any(t.kind == "cited" and t.path == "Insights/priority-stack.md" for t in ev.touches)


def test_system_reminder_records_injected_touch():
    """Spec §4.2: rivet-with-no-pen is the primary finding, so auto-injected
    context must be detected."""
    ev = parse_line(line(type="user", sessionId="s1", timestamp="t", isMeta=True,
                         message={"content":
                             "<system-reminder>System/Memory/feedback_x.md</system-reminder>"}))
    assert any(t.kind == "injected" and t.path == "System/Memory/feedback_x.md"
               for t in ev.touches)


def test_non_message_lines_are_ignored():
    for t in ("mode", "ai-title", "file-history-snapshot", "queue-operation"):
        assert parse_line(line(type=t, sessionId="s")) is None


def test_malformed_line_returns_none_rather_than_raising():
    """A format change must degrade to silence in ONE unit, not crash the feed."""
    assert parse_line("{not json") is None
    assert parse_line(line(type="assistant")) is None


def test_valid_json_non_dict_returns_none_rather_than_raising():
    """json.loads can succeed on non-object top-level values (int, null,
    string, list). Those must degrade to None too, not raise -- tail() has
    no try/except around parse_line and relies on this contract completely."""
    assert parse_line("42") is None
    assert parse_line("null") is None
    assert parse_line('"just a string"') is None
    assert parse_line("[1,2,3]") is None


def test_path_key_variant_notebook_path_records_tool_touch():
    """_PATH_KEYS covers more than file_path; exercise a second key."""
    ev = parse_line(line(type="assistant", sessionId="s1", timestamp="t",
                         message={"content": [
                             {"type": "tool_use", "name": "Read",
                              "input": {"notebook_path": "/vault/Projects/analysis.md"}}]}))
    assert any(t.kind == "tool" and t.path.endswith("Projects/analysis.md") for t in ev.touches)


def test_path_key_variant_path_records_tool_touch():
    ev = parse_line(line(type="assistant", sessionId="s1", timestamp="t",
                         message={"content": [
                             {"type": "tool_use", "name": "Edit",
                              "input": {"path": "/vault/Projects/edited.md"}}]}))
    assert any(t.kind == "tool" and t.path.endswith("Projects/edited.md") for t in ev.touches)


def test_same_turn_tool_and_prose_records_only_tool_not_cited():
    """A path both tool_use'd and named in prose in the same turn should
    stay one kind, not collect both -- kinds must remain distinct."""
    ev = parse_line(line(type="assistant", sessionId="s1", timestamp="t",
                         message={"content": [
                             {"type": "tool_use", "name": "Read",
                              "input": {"file_path": "/vault/Projects/lmf.md"}},
                             {"type": "text", "text": "see Projects/lmf.md for this"}]}))
    kinds = {t.kind for t in ev.touches if t.path.endswith("Projects/lmf.md")}
    assert kinds == {"tool"}


def test_norm_uses_cwd_to_match_tool_and_prose_paths_outside_vault_markers():
    """Outside /vault/ or /Marlin/, an absolute tool_use path under cwd and
    a bare relative prose path for the same file must normalize identically,
    or the same file gets two ledger keys and the tool/cited exclusion
    silently breaks."""
    cwd = "/home/operator/git/lmf/.worktrees/suggestion-box"
    ev = parse_line(line(type="assistant", sessionId="s1", timestamp="t", cwd=cwd,
                         message={"content": [
                             {"type": "tool_use", "name": "Read",
                              "input": {"file_path": cwd + "/features/suggestion_box/README.md"}},
                             {"type": "text",
                              "text": "see features/suggestion_box/README.md for this"}]}))
    assert ev.touches == [Touch("features/suggestion_box/README.md", "tool")]


def test_norm_fallback_when_no_cwd_and_no_marker():
    ev = parse_line(line(type="assistant", sessionId="s1", timestamp="t",
                         message={"content": [
                             {"type": "tool_use", "name": "Read",
                              "input": {"file_path": "/some/other/place/notes.md"}}]}))
    assert any(t.path == "some/other/place/notes.md" for t in ev.touches)


def test_tail_resumes_from_offset(tmp_path: Path):
    p = tmp_path / "s.jsonl"
    p.write_text(
        line(type="user", sessionId="s", timestamp="t",
             message={"content": "first"}) + "\n" +
        line(type="user", sessionId="s", timestamp="t",
             message={"content": "second"}) + "\n", encoding="utf-8")
    first = list(tail(p, 0))
    assert len(first) == 2
    assert list(tail(p, p.stat().st_size)) == []
