"""Read-only web reader for the household SOPs (GET only, no writes, no state).

Every request re-reads the SOP files and household.yaml, so an edit shows on the next refresh.
Every piece of file text is escaped before it reaches a page; the SOP address is matched against
the loaded file list and never turned into a filesystem path.
"""
import html
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlsplit
import re

from household.config import load_config
from household.mdrender import render, split_sections
from household.sops import find_sop, group_by_domain, load_sops, search

CSS = """
body{font:1.05rem/1.5 system-ui,sans-serif;margin:0 auto;padding:1rem;max-width:42rem;color:#1b1b1b;background:#fff}
a{color:#0b5cad}h1{font-size:1.5rem}h2{font-size:1.2rem;margin-top:1.6rem}
nav{margin-bottom:1rem}form{display:flex;gap:.5rem;margin:1rem 0}
input[type=search]{flex:1;font:inherit;padding:.5rem}button{font:inherit;padding:.5rem .8rem}
.meta{color:#555;font-size:.9rem}.retired{background:#fff3cd;border:1px solid #d4a600;padding:.6rem;margin:1rem 0}
.divider{border-top:3px solid #888;margin-top:2rem}.empty{background:#f2f2f2;padding:.6rem}
.hit{margin:.2rem 0 .8rem 1rem;color:#333;font-size:.95rem}
code,pre{background:#f2f2f2}code{overflow-wrap:anywhere}pre{padding:.6rem;overflow-x:auto}
.tablewrap{overflow-x:auto}table{border-collapse:collapse}
td,th{border:1px solid #bbb;padding:.3rem .5rem}.link{display:flex;gap:.5rem;margin:.8rem 0}
.link input{flex:1;font:inherit;padding:.4rem}
@media (prefers-color-scheme:dark){body{background:#161616;color:#eee}a{color:#7db7ff}
.meta{color:#aaa}.hit{color:#ccc}code,pre,.empty{background:#2a2a2a}.retired{background:#3a3000;border-color:#a88700}
td,th{border-color:#555}}
"""

esc = html.escape

# Fixed strings only: the link text is read from the DOM at runtime, never interpolated.
# navigator.clipboard exists only on https/localhost, so on a plain-http LAN page we fall
# back to selecting the text and telling the reader how to copy it by hand.
COPY_JS = ("var i=document.getElementById('lnk'),n=document.getElementById('cpnote');i.select();"
           "function f(){n.textContent='Selected — press and hold to copy'}"
           "if(navigator.clipboard){try{navigator.clipboard.writeText(i.value)"
           ".then(function(){n.textContent='Copied'},f)}catch(e){f()}}else{f()}")


def valid_base_url(raw) -> str | None:
    """The reader's base URL if it is http(s) with a host and nothing risky; else None (path only)."""
    if not isinstance(raw, str):
        return None
    raw = raw.strip()
    if not re.fullmatch(r"https?://[^\s<>\"'`/?#]+(/[^\s<>\"'`?#]*)?", raw):
        return None
    return raw.rstrip("/")


def page(title: str, body: str, status_nav: bool = True) -> str:
    nav = '<nav><a href="/">Home</a> · <a href="/sops">SOPs</a></nav>' if status_nav else ""
    return ("<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">"
            "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
            f"<title>{esc(title)}</title><style>{CSS}</style></head><body>{nav}{body}</body></html>")


def search_form(q: str = "", retired: bool = False) -> str:
    hidden = '<input type="hidden" name="retired" value="1">' if retired else ""
    return ('<form action="/sops" method="get"><input type="search" name="q" '
            f'value="{esc(q, quote=True)}" placeholder="Search the SOPs" aria-label="Search">'
            f'{hidden}<button type="submit">Search</button></form>')


def sop_href(sop) -> str:
    return "/sop/" + quote(sop.name.removesuffix(".md"), safe="")


def sop_item(sop, lines=()) -> str:
    updated = f' <span class="meta">updated {esc(sop.updated)}</span>' if sop.updated else ""
    tag = ' <span class="meta">(retired)</span>' if sop.status == "retired" else ""
    hits = "".join(f'<div class="hit">{esc(ln)}</div>' for ln in lines)
    return f'<li><a href="{esc(sop_href(sop), quote=True)}">{esc(sop.title)}</a>{tag}{updated}{hits}</li>'


def home_page() -> str:
    return page("Household", "<h1>Household</h1>" + search_form()
                + '<p><a href="/sops">All SOPs</a></p>')


def sops_page(sops, q: str, retired: bool) -> str:
    q = q.strip()
    toggle = ('<p><a href="/sops' + ("?" + "q=" + quote(q) if q else "") + '">Hide retired</a></p>'
              if retired else
              '<p><a href="/sops?' + ("q=" + quote(q) + "&amp;" if q else "") + 'retired=1">Show retired</a></p>')
    out = ["<h1>SOPs</h1>", search_form(q, retired)]
    hits = search(sops, q, retired) if q else []
    if q:
        if hits:
            out.append(f"<p class=\"meta\">{len(hits)} found for “{esc(q)}”</p><ul>"
                       + "".join(sop_item(h.sop, h.lines) for h in hits) + "</ul>")
        else:
            out.append(f"<p class=\"empty\">Nothing found for “{esc(q)}”.</p>")
    else:
        groups = group_by_domain(sops, retired)
        if not groups:
            out.append('<p class="empty">No SOPs yet.</p>')
        for domain, items in groups:
            out.append(f"<h2>{esc(domain)}</h2><ul>" + "".join(sop_item(s) for s in items) + "</ul>")
    out.append(toggle)
    return page("SOPs", "".join(out))


def drop_title_line(text: str) -> str:
    """Remove only the first non-blank line, and only when it is the `# title` heading."""
    lines = text.splitlines(keepends=True)
    for i, ln in enumerate(lines):
        if ln.strip():
            if ln.startswith("# "):
                del lines[i]
            break
    return "".join(lines)


def sop_page(sop, base_url: str | None) -> str:
    path = sop_href(sop)
    link = esc((base_url + path) if base_url else path, quote=True)
    used: set[str] = set()
    everyone, rest = [], []
    for heading, text in split_sections(sop.body):
        if heading is None:
            text = drop_title_line(text)
            if text.strip():
                rest.append(text)
        elif heading.strip().lower() == "for everyone":
            everyone.append(text)
        else:
            rest.append(text)
    out = [f"<h1>{esc(sop.title)}</h1>"]
    meta = f"updated {esc(sop.updated)}" if sop.updated else ""
    out.append(f'<p class="meta">{esc(sop.domain)}{" · " + meta if meta else ""}</p>')
    if sop.status == "retired":
        out.append('<div class="retired"><strong>Retired.</strong> This procedure is no longer '
                   'in use. Do not follow it.</div>')
    out.append('<div class="link"><input id="lnk" readonly aria-label="Link to this SOP" '
               f'value="{link}" onfocus="this.select()">'
               '<button type="button" onclick="'
               + COPY_JS + '">Copy link</button> <span id="cpnote" class="meta" role="status"></span></div>')
    if everyone:
        out.extend(render(t, used) for t in everyone)
    else:
        out.append('<p class="empty">No “For everyone” steps yet.</p>')
    if rest:
        out.append('<div class="divider"></div><h2>Details for the seat holder</h2>')
        out.extend(render(t, used) for t in rest)
    return page(sop.title, "".join(out))


def not_found_page() -> str:
    return page("Not found", '<h1>Not found</h1><p>There is no such page. '
                '<a href="/sops">Back to the SOPs</a></p>')


def error_page() -> str:
    return page("Error", '<h1>Something went wrong</h1><p>The page could not be built. '
                '<a href="/sops">Back to the SOPs</a></p>')


def method_page() -> str:
    return page("Not allowed", "<h1>Read only</h1><p>This page only answers GET.</p>", False)


class Handler(BaseHTTPRequestHandler):
    vault: Path
    server_version = "household"
    sys_version = ""

    def log_message(self, format, *args):   # no per-request logging (run log is startup-only)
        pass

    def _send(self, code: int, body: str, extra=None):
        data = body.encode("utf-8", errors="replace")
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Length", str(len(data)))
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def _base_url(self) -> str | None:
        try:
            raw = load_config(self.vault).sop_reader_url
        except Exception:                      # a broken config only means no full link
            return None
        return valid_base_url(raw)

    def _route(self) -> tuple[int, str]:
        parts = urlsplit(self.path)
        query = parse_qs(parts.query)
        path = parts.path
        if path == "/":
            return 200, home_page()
        if path == "/sops":
            q = query.get("q", [""])[0]
            retired = query.get("retired", [""])[0] == "1"
            return 200, sops_page(load_sops(self.vault), q, retired)
        if path.startswith("/sop/"):
            name = unquote(path[len("/sop/"):])
            sop = find_sop(load_sops(self.vault), name + ".md") if name else None
            if sop is None:
                return 404, not_found_page()
            return 200, sop_page(sop, self._base_url())
        return 404, not_found_page()

    def do_GET(self):
        try:
            code, body = self._route()
        except Exception:                      # nothing about the failure reaches the response
            code, body = 500, error_page()
        self._send(code, body)

    def _refuse(self):
        self._send(405, method_page(), {"Allow": "GET"})

    do_POST = do_PUT = do_DELETE = do_PATCH = do_HEAD = do_OPTIONS = _refuse


def make_server(vault: Path, host: str, port: int) -> ThreadingHTTPServer:
    handler = type("BoundHandler", (Handler,), {"vault": Path(vault)})
    return ThreadingHTTPServer((host, port), handler)
