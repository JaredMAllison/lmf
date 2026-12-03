"""Tests for the panel's JavaScript, executed under node.

The escaping, the accordion and the redraw-suppression all live in JS, so a
Python assertion about a Python data structure proves nothing about any of them.
These tests extract the <script> block out of panel.html verbatim and run it
under node against a minimal stand-in for the two browser APIs it touches
(document and EventSource), then assert on the actual rendered string.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from features.suggestion_box.composer import Composer
from features.suggestion_box.config import Config
from features.suggestion_box.ledger import TouchLedger

PANEL = Path(__file__).resolve().parents[1] / "panel.html"
NODE = shutil.which("node")

pytestmark = pytest.mark.skipif(NODE is None, reason="node is required to run panel.html's JS")

# Stand-in for the browser. APP counts writes so the "did we touch the DOM?"
# question (I5) is answerable; querySelectorAll rebuilds header stubs from the
# markup actually written, decoding entities the way a real DOM would, so
# h.parentElement.dataset.cat carries the same value the browser would give.
HARNESS = r"""
const APP = {
  _html: "connecting…",
  writes: 0,
  get innerHTML() { return this._html; },
  set innerHTML(v) { this._html = v; this.writes += 1; },
};
function decodeEntities(s) {
  return s.replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/&quot;/g, '"')
          .replace(/&#39;/g, "'").replace(/&amp;/g, "&");
}
globalThis.APP = APP;
globalThis.handlers = [];
globalThis.document = {
  getElementById: () => APP,
  querySelectorAll: () => {
    const cats = [...APP.innerHTML.matchAll(/data-cat="([^"]*)"/g)]
      .map(m => decodeEntities(m[1]));
    globalThis.handlers = cats.map(c => ({ parentElement: { dataset: { cat: c } } }));
    return globalThis.handlers;
  },
};
globalThis.EventSource = function () { this.onmessage = null; this.onerror = null; };
"""

TAIL = 'console.log("__RESULT__" + JSON.stringify({html: APP.innerHTML, writes: APP.writes}));'


def panel_script() -> str:
    body = PANEL.read_text(encoding="utf-8")
    return re.search(r"<script>(.*?)</script>", body, re.S).group(1)


def run_js(tmp_path: Path, body: str) -> dict:
    """Run the panel's real script plus `body`, return {html, writes}."""
    js = tmp_path / "panel_harness.js"
    js.write_text("\n".join([HARNESS, panel_script(), body, TAIL]), encoding="utf-8")
    proc = subprocess.run([NODE, str(js)], capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0, proc.stderr
    line = [ln for ln in proc.stdout.splitlines() if ln.startswith("__RESULT__")][-1]
    return json.loads(line[len("__RESULT__"):])


def state(categories, status="ok", stale=()):
    return {"status": status, "stale_adapters": list(stale), "categories": categories}


def cat(name, count=1, rows=(), rivets=0):
    return {"category": name, "count": count, "length": len(rows),
            "rows": [{"path": p, "score": 9.0, "icons": {}} for p in rows],
            "rivets": rivets}


def test_script_block_is_syntactically_valid(tmp_path):
    """Cheap guard: everything below runs the script, but a syntax error there
    would surface as an opaque harness failure rather than as itself."""
    js = tmp_path / "check.js"
    js.write_text(panel_script(), encoding="utf-8")
    proc = subprocess.run([NODE, "--check", str(js)], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr


# --- C2 -------------------------------------------------------------------

def test_a_filename_containing_markup_renders_inert(tmp_path):
    """C2: r.path is Loom's raw JSON, and POSIX permits every byte but "/" and
    NUL in a filename. A vault file literally named with an <img onerror=...>
    payload must reach the panel as text, not as a live element. Driven end to
    end: real file on disk -> Composer.compose -> the panel's own render()."""
    vault = tmp_path / "vault"
    (vault / "Projects").mkdir(parents=True)
    evil = '<img src=x onerror="alert(1)">.md'
    (vault / "Projects" / evil).write_text("body\n", encoding="utf-8")
    rel = f"Projects/{evil}"

    cfg = Config(vault_path=vault, loom_url="", ledger_path=tmp_path / "l.jsonl",
                 window_n=8, lam=0.7, mu=0.85, assistant_weight=0.3, k=3.0,
                 threshold=1.0, port=0)
    census = Composer(cfg).compose([(rel, 9.0)], TouchLedger(tmp_path / "l.jsonl"))
    assert census[0]["rows"][0]["path"] == rel, "the payload must survive to the row"

    out = run_js(tmp_path, f"render({json.dumps(state(census))});")
    html = out["html"]
    assert "<img" not in html, f"live markup reached the DOM: {html}"
    assert "&lt;img src=x onerror=&quot;alert(1)&quot;&gt;" in html
    assert "onerror=\"alert" not in html


def test_stale_adapter_names_are_escaped(tmp_path):
    """Defense in depth: the stale list is code-controlled today, but it is the
    one other place an outside string could reach innerHTML."""
    out = run_js(tmp_path, f"render({json.dumps(state([], stale=['<b>x</b>']))});")
    assert "<b>" not in out["html"]
    assert "&lt;b&gt;" in out["html"]


# --- C1 -------------------------------------------------------------------

def test_healthy_but_empty_renders_a_visible_resting_state(tmp_path):
    """C1: status ok with zero categories is every cold boot and every decay to
    empty. Rendering nothing makes a healthy index indistinguishable from a
    broken one, which is the single failure spec §8 exists to prevent."""
    out = run_js(tmp_path, f"render({json.dumps(state([]))});")
    html = out["html"]
    assert html.strip(), "healthy-empty rendered as blank space"
    assert "nothing ranking yet" in html
    assert 'class="rest"' in html
    assert 'class="warn"' not in html, "a resting state must not be styled as an error"


def test_degraded_state_still_looks_different_from_resting(tmp_path):
    """The pair matters more than either alone: if these two ever render the
    same, C1's fix has swallowed the degraded signal."""
    resting = run_js(tmp_path, f"render({json.dumps(state([]))});")["html"]
    broken = run_js(tmp_path, f"render({json.dumps(state([], status='index_unavailable'))});")["html"]
    assert resting != broken
    assert 'class="warn"' in broken and "Loom unreachable" in broken


# --- I4 -------------------------------------------------------------------

def test_clicking_a_header_repaints_immediately(tmp_path):
    """I4: render() is otherwise only called by the 2s server tick, so a click
    was invisible for up to 2000ms. The handler must repaint synchronously."""
    payload = json.dumps(state([cat("Projects", 2, ["Projects/a.md"]),
                                cat("Tasks", 1, ["Tasks/t.md"])]))
    out = run_js(tmp_path, f"""
      render({payload});
      const before = APP.writes;
      handlers[1].onclick();          // click the second (Tasks) header
      globalThis.__clickWrites = APP.writes - before;
    """ + 'console.log("__CLICK__" + globalThis.__clickWrites);')
    html = out["html"]
    assert '<div class="cat open" data-cat="Tasks"' in html
    assert '<div class="cat dim" data-cat="Projects"' in html


# --- I5 -------------------------------------------------------------------

def test_identical_payload_does_not_touch_the_dom(tmp_path):
    """I5: a wholesale innerHTML rebuild every 2s clears any in-progress text
    selection, so paths cannot be copied. An unchanged payload must be a no-op."""
    payload = json.dumps(state([cat("Projects", 1, ["Projects/a.md"])]))
    out = run_js(tmp_path, f"render({payload}); render({payload}); render({payload});")
    assert out["writes"] == 1


def test_changed_payload_does_repaint(tmp_path):
    """The other side of I5 — the skip must not be able to freeze the panel."""
    a = json.dumps(state([cat("Projects", 1, ["Projects/a.md"])]))
    b = json.dumps(state([cat("Projects", 2, ["Projects/a.md", "Projects/b.md"])]))
    out = run_js(tmp_path, f"render({a}); render({b});")
    assert out["writes"] == 2


def test_click_is_not_swallowed_by_the_identity_skip(tmp_path):
    """The one place I4 and I5 fight: re-clicking the already-open header yields
    a byte-identical payload, and the explicit render request must still win."""
    payload = json.dumps(state([cat("Projects", 1, ["Projects/a.md"])]))
    out = run_js(tmp_path, f"render({payload}); handlers[0].onclick();")
    assert out["writes"] == 2


def test_repaints_after_a_fault_even_if_payload_is_unchanged(tmp_path):
    """Regression on the I5 cache: a disconnect writes over the panel outside
    render(), so a cached payload that still matches would otherwise leave the
    'feed disconnected' banner up forever after the feed came back."""
    payload = json.dumps(state([cat("Projects", 1, ["Projects/a.md"])]))
    out = run_js(tmp_path, f"render({payload}); showFault('feed disconnected'); render({payload});")
    assert "feed disconnected" not in out["html"]
    assert 'data-cat="Projects"' in out["html"]


# --- I6 -------------------------------------------------------------------

def test_open_category_decaying_out_reseats_the_selection(tmp_path):
    """I6: `open` naming a category that has since decayed left every category
    dim with nothing expanded and no signal that focus had been lost."""
    first = json.dumps(state([cat("Projects", 1, ["Projects/a.md"]),
                              cat("Tasks", 1, ["Tasks/t.md"])]))
    second = json.dumps(state([cat("Tasks", 1, ["Tasks/t.md"]),
                               cat("Insights", 1, ["Insights/i.md"])]))
    out = run_js(tmp_path, f"render({first}); render({second});")
    html = out["html"]
    assert html.count('class="cat open"') == 1, html
    assert '<div class="cat open" data-cat="Tasks"' in html


def test_surviving_open_category_keeps_focus(tmp_path):
    """The guard on the I6 fix: re-seating must only happen when the selection
    is actually gone, or every tick would yank focus back to the first header."""
    first = json.dumps(state([cat("Projects", 1, ["Projects/a.md"]),
                              cat("Tasks", 1, ["Tasks/t.md"])]))
    second = json.dumps(state([cat("Projects", 1, ["Projects/a.md"]),
                               cat("Tasks", 2, ["Tasks/t.md", "Tasks/u.md"])]))
    out = run_js(tmp_path, f"""
      render({first});
      handlers[1].onclick();   // operator opens Tasks
      render({second});        // Tasks survives, so Tasks stays open
    """)
    assert '<div class="cat open" data-cat="Tasks"' in out["html"]


# --- m8 -------------------------------------------------------------------

def test_malformed_payload_surfaces_a_warning(tmp_path):
    """m8: an uncaught SyntaxError in onmessage left stale content on screen
    with no signal. §8 forbids failing calmly anywhere in this component."""
    out = run_js(tmp_path, """
      render({status: "ok", stale_adapters: [], categories: []});
      es.onmessage({data: "{not json"});
    """)
    assert 'class="warn"' in out["html"]
    assert "malformed update" in out["html"]
