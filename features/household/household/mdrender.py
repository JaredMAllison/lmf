"""Render the small markdown subset used by SOPs to safe HTML.

Pure functions: no file or HTTP access. All source text is HTML-escaped
before any inline markup is applied, so inline rules only wrap escaped text.
Unknown constructs fall through as escaped paragraph text, never dropped.
"""

import html
import re

_FENCE = re.compile(r"^```")
_HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
_OL = re.compile(r"^\d+\.\s+(.*)$")
_UL = re.compile(r"^[-*]\s+(.*)$")
_TABLE_SEP = re.compile(r"^\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?\s*$")
_CODE = re.compile(r"(`[^`]+`)")
_LINK = re.compile(r"\[([^\]]+)\]\(([^\s)]+)\)")
_BOLD = re.compile(r"\*\*(.+?)\*\*")
_ITALIC = re.compile(r"\*([^*\s](?:[^*]*[^*\s])?)\*")
_VAULT = re.compile(r"^SOPs/([A-Za-z0-9_-]+)\.md(#[A-Za-z0-9_-]+)?$")
_CITE = re.compile(r"(?<![\w/.\-])SOPs/([A-Za-z0-9_-]+)\.md(?:#([a-z0-9-]+))?(?![\w\-])")
_ANCHOR = re.compile(r"^#[A-Za-z0-9_-]*$")
_HTTP = re.compile(r"^https?://[^\s<>\"']+$")


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def _unique(base: str, used: set[str]) -> str:
    candidate, n = base, 1
    while candidate in used:
        n += 1
        candidate = f"{base}-{n}"
    used.add(candidate)
    return candidate


def _href(target: str) -> str | None:
    """Return a safe href for an (unescaped) link target, or None."""
    if _HTTP.match(target) or _ANCHOR.match(target):
        return target
    m = _VAULT.match(target)
    if m:
        return f"/sop/{m.group(1)}{m.group(2) or ''}"
    return None


def _cite_href(m: re.Match) -> str:
    return f"/sop/{m.group(1)}" + (f"#{m.group(2)}" if m.group(2) else "")


def _autolink(escaped: str) -> str:
    """Link bare `SOPs/<name>.md[#anchor]` citations in escaped, non-code text."""
    return _CITE.sub(lambda m: f'<a href="{_cite_href(m)}">{m.group(0)}</a>', escaped)


def _emphasis(escaped: str) -> str:
    escaped = _BOLD.sub(r"<strong>\1</strong>", escaped)
    return _ITALIC.sub(r"<em>\1</em>", escaped)


def _links_and_emphasis(escaped: str) -> str:
    out, pos = [], 0
    for m in _LINK.finditer(escaped):
        out.append(_emphasis(_autolink(escaped[pos:m.start()])))
        label = _emphasis(m.group(1))
        href = _href(html.unescape(m.group(2)))
        if href is None:
            out.append(f"{label} ({m.group(2)})")
        else:
            out.append(f'<a href="{html.escape(href, quote=True)}">{label}</a>')
        pos = m.end()
    out.append(_emphasis(_autolink(escaped[pos:])))
    return "".join(out)


def _inline(text: str) -> str:
    escaped = html.escape(text, quote=True)
    parts = _CODE.split(escaped)
    return "".join(
        _code_span(p[1:-1]) if i % 2 else _links_and_emphasis(p)
        for i, p in enumerate(parts)
    )


def _code_span(escaped: str) -> str:
    m = _CITE.fullmatch(escaped)
    if m:
        return f'<a href="{_cite_href(m)}"><code>{escaped}</code></a>'
    return f"<code>{escaped}</code>"


def _cells(line: str) -> list[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def render(markdown: str, used_ids: set[str] | None = None) -> str:
    used = used_ids if used_ids is not None else set()
    lines = markdown.splitlines()
    out: list[str] = []
    section_base, step_n = "top", 0
    i = 0
    while i < len(lines):
        line = lines[i]
        if not line.strip():
            i += 1
            continue
        if _FENCE.match(line):
            i += 1
            code = []
            while i < len(lines) and not _FENCE.match(lines[i]):
                code.append(lines[i])
                i += 1
            i += 1  # closing fence (or end of input)
            out.append("<pre><code>" + html.escape("\n".join(code)) + "</code></pre>")
            continue
        m = _HEADING.match(line)
        if m:
            level = len(m.group(1))
            hid = _unique(slugify(m.group(2)) or "section", used)
            if level == 2:
                section_base, step_n = hid, 0
            out.append(f'<h{level} id="{hid}">{_inline(m.group(2))}</h{level}>')
            i += 1
            continue
        if _OL.match(line):
            items = []
            start = step_n + 1
            while i < len(lines) and _OL.match(lines[i]):
                text = _OL.match(lines[i]).group(1)
                i += 1
                while i < len(lines) and lines[i].startswith((" ", "\t")) and lines[i].strip() \
                        and not _OL.match(lines[i].lstrip()) and not _UL.match(lines[i].lstrip()):
                    text += " " + lines[i].strip()
                    i += 1
                step_n += 1
                sid = _unique(f"{section_base}-{step_n}", used)
                items.append(
                    f'<li id="{sid}"><a class="steplink" href="#{sid}">&#128279;</a> '
                    f"{_inline(text)}</li>"
                )
            out.append(f'<ol start="{start}">' + "".join(items) + "</ol>")
            continue
        if _UL.match(line):
            items = []
            while i < len(lines) and _UL.match(lines[i]):
                items.append(f"<li>{_inline(_UL.match(lines[i]).group(1))}</li>")
                i += 1
            out.append("<ul>" + "".join(items) + "</ul>")
            continue
        if line.lstrip().startswith("|") and i + 1 < len(lines) and _TABLE_SEP.match(lines[i + 1].strip()):
            head = "".join(f"<th>{_inline(c)}</th>" for c in _cells(line))
            i += 2
            rows = []
            while i < len(lines) and lines[i].lstrip().startswith("|"):
                rows.append("<tr>" + "".join(f"<td>{_inline(c)}</td>" for c in _cells(lines[i])) + "</tr>")
                i += 1
            out.append(f'<div class="tablewrap"><table><thead><tr>{head}</tr></thead>'
                       f"<tbody>{''.join(rows)}</tbody></table></div>")
            continue
        para = [line.strip()]
        i += 1
        while i < len(lines) and lines[i].strip() and not (
            _FENCE.match(lines[i]) or _HEADING.match(lines[i]) or _OL.match(lines[i]) or _UL.match(lines[i])
        ):
            para.append(lines[i].strip())
            i += 1
        out.append(f"<p>{_inline(' '.join(para))}</p>")
    return "\n".join(out)


def split_sections(markdown: str) -> list[tuple[str | None, str]]:
    """Split at `## ` headings (outside code fences). Preamble is (None, text)
    and is omitted when empty."""
    sections: list[tuple[str | None, list[str]]] = [(None, [])]
    in_fence = False
    for line in markdown.splitlines(keepends=True):
        if _FENCE.match(line):
            in_fence = not in_fence
        elif not in_fence and re.match(r"^##\s+\S", line):
            sections.append((line[2:].strip().rstrip("#").strip(), []))
        sections[-1][1].append(line)
    return [(h, "".join(ls)) for h, ls in sections if h is not None or "".join(ls).strip()]
