import json
import os
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from household.web import make_server

FEATURE_ROOT = Path(__file__).resolve().parent.parent

LAUNDRY = ("---\ntitle: Laundry Room\ndomain: home\nupdated: 2026-11-01\nstatus: active\n---\n"
           "# Laundry Room\n\n## Purpose\nKeep the dryer vent clear.\n\n"
           "## For everyone\n1. Empty the lint trap.\n2. Wipe the lid.\n\n"
           "## Steps\n1. Pull the vent hose quarterly.\n")
BOOKS = ("---\ntitle: Petty Cash Book\ndomain: money\nupdated: 2026-10-02\n---\n"
         "## For everyone\n1. Write in the notebook.\n\n## Steps\n1. Count the tin on Sunday.\n")
OLD = ("---\ntitle: Old Gate Code\ndomain: home\nstatus: retired\n---\n"
       "## For everyone\n1. Type the old code.\n")
NOSECTION = "---\ntitle: Plain Notes\ndomain: home\n---\n## Steps\n1. Just steps.\n"


def put(vault, name, text):
    (vault / "SOPs").mkdir(exist_ok=True)
    (vault / "SOPs" / name).write_text(text, encoding="utf-8")


@pytest.fixture
def sopvault(vault):
    for p in (vault / "SOPs").iterdir():
        p.unlink()
    put(vault, "laundry.md", LAUNDRY)
    put(vault, "books.md", BOOKS)
    put(vault, "old-gate.md", OLD)
    put(vault, "plain.md", NOSECTION)
    return vault


def run_server(vault):
    srv = make_server(vault, "127.0.0.1", 0)
    t = threading.Thread(target=lambda: srv.serve_forever(0.02), daemon=True)
    t.start()
    return srv, t, f"http://127.0.0.1:{srv.server_address[1]}"


@pytest.fixture
def server(sopvault):
    srv, t, url = run_server(sopvault)
    yield url
    srv.shutdown()
    srv.server_close()
    t.join(5)


def get(url):
    try:
        with urllib.request.urlopen(url, timeout=5) as r:
            return r.status, r.read().decode("utf-8"), r.headers
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8"), e.headers


def test_home_links_to_sops(server):
    status, body, headers = get(server + "/")
    assert status == 200
    assert 'href="/sops"' in body and "<form" in body and 'name="q"' in body
    assert headers["Content-Type"] == "text/html; charset=utf-8"
    assert headers["X-Content-Type-Options"] == "nosniff"


def test_sops_grouped_by_domain(server):
    _, body, _ = get(server + "/sops")
    assert body.index("home") < body.index("money")
    assert "Laundry Room" in body and "Petty Cash Book" in body
    assert 'href="/sop/laundry"' in body
    assert "2026-11-01" in body
    assert "Old Gate Code" not in body


def test_search_results_and_lines(server):
    _, body, _ = get(server + "/sops?q=dryer")
    assert "Laundry Room" in body and "Keep the dryer vent clear." in body
    assert "Petty Cash Book" not in body


def test_search_with_no_match_says_so_and_escapes_query(server):
    _, body, _ = get(server + "/sops?q=%3Cscript%3Ealert(1)%3C/script%3E")
    assert "<script>" not in body
    assert "&lt;script&gt;" in body


def test_empty_query_shows_full_list(server):
    _, full, _ = get(server + "/sops")
    status, blank, _ = get(server + "/sops?q=%20")
    assert status == 200
    for title in ("Laundry Room", "Petty Cash Book", "Plain Notes"):
        assert title in blank and title in full


def test_missing_sops_dir_is_empty_page(tmp_path):
    (tmp_path / "household.yaml").write_text("members:\n  - alice\nseat_holder: alice\n")
    srv, t, url = run_server(tmp_path)
    try:
        status, body, _ = get(url + "/sops")
    finally:
        srv.shutdown(); srv.server_close(); t.join(5)
    assert status == 200 and "Traceback" not in body


def test_sop_page_for_everyone_first(server):
    status, body, _ = get(server + "/sop/laundry")
    assert status == 200
    a = body.index("Empty the lint trap")
    b = body.index("Details for the seat holder")
    c = body.index("Keep the dryer vent clear")
    d = body.index("Pull the vent hose")
    assert a < b < c < d
    assert "2026-11-01" in body


def test_sop_page_without_for_everyone_says_so(server):
    _, body, _ = get(server + "/sop/plain")
    assert "No “For everyone” steps yet" in body
    assert "Just steps." in body


def test_sop_text_is_escaped(server, sopvault):
    put(sopvault, "evil.md", "---\ntitle: <b>Evil</b>\ndomain: <i>x</i>\nupdated: <u>\n---\n"
                             "## For everyone\n<script>alert(1)</script>\n")
    for url in ("/sop/evil", "/sops"):
        _, body, _ = get(server + url)
        assert "<script>" not in body and "<b>Evil" not in body and "<u>" not in body
    _, body, _ = get(server + "/sop/evil")
    assert "&lt;script&gt;" in body


def test_retired_hidden_shown_on_request_and_bannered(server):
    _, body, _ = get(server + "/sops")
    assert "Old Gate Code" not in body and "retired=1" in body
    _, body, _ = get(server + "/sops?retired=1")
    assert "Old Gate Code" in body
    _, body, _ = get(server + "/sops?q=gate&retired=1")
    assert "Old Gate Code" in body
    _, body, _ = get(server + "/sops?q=gate")
    assert "Old Gate Code" not in body
    status, body, _ = get(server + "/sop/old-gate")
    assert status == 200 and "Retired" in body


@pytest.mark.parametrize("path", ["/sop/nope", "/sop/..%2Fhousehold.yaml", "/sop/%2Fetc%2Fpasswd",
                                  "/sop/", "/sop/laundry%00", "/elsewhere"])
def test_unknown_and_traversal_names_404(server, path):
    status, body, _ = get(server + path)
    assert status == 404
    assert "members:" not in body and "root:" not in body
    assert 'href="/sops"' in body


def test_underscore_template_not_served(server, sopvault):
    put(sopvault, "_hidden.md", "## For everyone\nsecret\n")
    assert get(server + "/sop/_hidden")[0] == 404


@pytest.mark.parametrize("method", ["POST", "PUT", "DELETE", "PATCH"])
def test_non_get_is_405(server, method):
    req = urllib.request.Request(server + "/sops", data=b"x=1", method=method)
    with pytest.raises(urllib.error.HTTPError) as e:
        urllib.request.urlopen(req, timeout=5)
    assert e.value.code == 405


def test_live_reload(server, sopvault):
    assert "dryer vent" in get(server + "/sop/laundry")[1]
    put(sopvault, "laundry.md", LAUNDRY.replace("dryer vent", "washer seal"))
    body = get(server + "/sop/laundry")[1]
    assert "washer seal" in body and "dryer vent" not in body


def test_exception_gives_plain_500(sopvault, monkeypatch):
    import household.web as web
    def boom(*a, **k):
        raise RuntimeError("secret internal /home/x/path")
    monkeypatch.setattr(web, "load_sops", boom)
    srv, t, url = run_server(sopvault)
    try:
        status, body, _ = get(url + "/sops")
    finally:
        srv.shutdown(); srv.server_close(); t.join(5)
    assert status == 500
    assert "secret" not in body and "Traceback" not in body and "/home" not in body


def test_full_link_uses_sop_reader_url(sopvault):
    with (sopvault / "household.yaml").open("a") as f:
        f.write("sop_reader_url: http://example.lan:7860\n")
    srv, t, url = run_server(sopvault)
    try:
        _, body, _ = get(url + "/sop/laundry")
    finally:
        srv.shutdown(); srv.server_close(); t.join(5)
    assert "http://example.lan:7860/sop/laundry" in body


def test_without_sop_reader_url_shows_path(server):
    _, body, _ = get(server + "/sop/laundry")
    assert 'value="/sop/laundry"' in body


def test_bad_config_means_no_full_link_not_500(sopvault):
    (sopvault / "household.yaml").write_text("members: []\n")
    srv, t, url = run_server(sopvault)
    try:
        status, body, _ = get(url + "/sop/laundry")
    finally:
        srv.shutdown(); srv.server_close(); t.join(5)
    assert status == 200 and "Empty the lint trap" in body


def test_serve_logs_exactly_one_startup_line(sopvault):
    log = sopvault / "Logs" / "household.log"
    before = log.read_text().count("\n") if log.exists() else 0
    proc = subprocess.Popen([sys.executable, "-m", "household", "serve", "--vault", str(sopvault),
                             "--host", "127.0.0.1", "--port", "0"], cwd=FEATURE_ROOT,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        line = proc.stdout.readline()          # the printed URL means the log line is written
        assert "http://" in line
        port = int(line.strip().rsplit(":", 1)[1].split("/")[0])
        assert get(f"http://127.0.0.1:{port}/sops")[0] == 200
        time.sleep(0.2)
    finally:
        proc.terminate()
        proc.wait(10)
        proc.stdout.close(); proc.stderr.close()
    lines = log.read_text().splitlines()
    assert len(lines) == before + 1
    rec = json.loads(lines[-1])
    assert rec["command"] == "serve" and rec["status"] == "ok"


@pytest.mark.parametrize("bad", ["gretchen.lan:7860", "javascript:alert(1)", "http://x/\"><script>", "ftp://h"])
def test_bad_sop_reader_url_is_path_only_and_not_an_error(sopvault, bad):
    from household.config import load_config
    with (sopvault / "household.yaml").open("a") as f:
        f.write(f"sop_reader_url: {bad!r}\n")
    load_config(sopvault)                      # money commands must not be stopped by it
    srv, t, url = run_server(sopvault)
    try:
        status, body, _ = get(url + "/sop/laundry")
    finally:
        srv.shutdown(); srv.server_close(); t.join(5)
    assert status == 200 and 'value="/sop/laundry"' in body
    assert "<script>" not in body and "javascript:" not in body


def test_preamble_keeps_everything_but_the_title_line(server, sopvault):
    put(sopvault, "pre.md", "---\ntitle: Pre Title\ndomain: home\n---\n# Pre Title\n\n"
                            "```\n# keep this comment\n```\n\n# Other\n\n"
                            "## For everyone\n1. Do it.\n")
    _, body, _ = get(server + "/sop/pre")
    assert "keep this comment" in body and "Other" in body
    assert body.count("Pre Title") == 2        # <title> and the one h1; the source title line is dropped


def test_non_utf8_file_name_does_not_break_the_list(sopvault):
    try:
        fd = os.open(os.fsencode(sopvault / "SOPs") + b"/caf\xe9.md", os.O_CREAT | os.O_WRONLY)
        os.close(fd)
    except OSError:
        pytest.skip("filesystem refuses non-UTF-8 names")
    srv, t, url = run_server(sopvault)
    try:
        status, body, _ = get(url + "/sops")
    finally:
        srv.shutdown(); srv.server_close(); t.join(5)
    assert status == 200 and "Laundry Room" in body and "Petty Cash Book" in body


def test_send_survives_surrogates_in_body():
    from household.web import Handler

    class Fake:
        command = "GET"
        def __init__(self): self.out = b""; self.wfile = self
        def write(self, d): self.out = d
        def send_response(self, c): pass
        def send_header(self, k, v): pass
        def end_headers(self): pass
    f = Fake()
    Handler._send(f, 200, "a\udce9b")
    assert f.out.decode("utf-8") == "a?b"


def test_retired_status_is_case_insensitive(sopvault):
    put(sopvault, "shout.md", "---\ntitle: Shouty Old\nstatus: Retired\n---\n"
        "## For everyone\n1. Zorp the gate.\n")
    srv, t, url = run_server(sopvault)
    try:
        _, listing, _ = get(url + "/sops")
        _, found, _ = get(url + "/sops?q=zorp")
        _, page_, _ = get(url + "/sop/shout")
    finally:
        srv.shutdown(); srv.server_close(); t.join(5)
    assert "Shouty Old" not in listing and "Shouty Old" not in found
    assert "Retired." in page_ and 'class="retired"' in page_


def test_sop_page_autolinks_bare_citation(sopvault):
    put(sopvault, "cites.md", "---\ntitle: Cites\n---\n## For everyone\n1. See SOPs/other.md#steps-1 first.\n")
    srv, t, url = run_server(sopvault)
    try:
        _, body, _ = get(url + "/sop/cites")
    finally:
        srv.shutdown(); srv.server_close(); t.join(5)
    assert 'href="/sop/other#steps-1"' in body


def test_copy_button_has_selection_fallback_and_no_interpolation(server):
    _, body, _ = get(server + "/sop/laundry")
    assert "Selected — press and hold to copy" in body
    handler = body.split('<button type="button" onclick="', 1)[1].split('">Copy link', 1)[0]
    assert "/sop/laundry" not in handler and "laundry" not in handler
    assert "navigator.clipboard" in handler


def test_page_css_scrolls_wide_tables_and_wraps_code(server):
    _, body, _ = get(server + "/sop/laundry")
    assert ".tablewrap{overflow-x:auto" in body
    assert "overflow-wrap:anywhere" in body
