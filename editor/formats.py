import re
from html import escape

from bs4 import BeautifulSoup, Tag

from .clean import HEADINGS, clean, safe_href

MARK = re.compile(r"([\\`*_\[\]<>])")
LINE = re.compile(r"^(\s*)([#>+-]|\d+[.)])(?=\s|$)", re.M)
LINK = re.compile(r"\[([^\]\n]{1,400})\]\(([^()\s]{1,2000}(?:\([^()\s]*\)[^()\s]*)?)\)")
BOLD = re.compile(r"\*\*(?=\S)(.+?)(?<=\S)\*\*")
ITALIC = re.compile(r"(?<![\w*])[*_](?=[^\s*_])([^*_\n]+?)(?<=[^\s*_])[*_](?![\w*])")
ITEM = re.compile(r"^(\s*)(?:([-*+\u2022])|(\d+)[.)])\s+(.*)$")
HEAD = re.compile(r"^(#{1,6})\s+(.*?)\s*#*$")
STYLE = ("body{font:16px/1.6 Arial,sans-serif;max-width:760px;margin:40px auto;padding:0 20px;color:#1b1d22}"
         "h1,h2,h3{line-height:1.3}table{border-collapse:collapse}td,th{border:1px solid #ccc;padding:6px 10px;"
         "text-align:left;vertical-align:top}")


def _md(node):
    out = []
    for c in node.children:
        if not isinstance(c, Tag):
            out.append(MARK.sub(r"\\\1", str(c)))
        elif c.name == "br":
            out.append("  \n")
        elif c.name in ("strong", "em"):
            mark, inner = "**" if c.name == "strong" else "*", _md(c)
            bare = inner.strip()
            out.append(inner.replace(bare, f"{mark}{bare}{mark}", 1) if bare else inner)
        elif c.name == "a":
            href = c.get("href", "").replace("(", "%28").replace(")", "%29").replace(" ", "%20")
            out.append(f"[{_md(c).strip()}]({href})")
        elif c.name not in ("ul", "ol"):
            out.append(_md(c))
    return "".join(out)


def _rows(node, deep=0):
    out = []
    for n, li in enumerate(node.find_all("li", recursive=False), 1):
        mark = f"{n}." if node.name == "ol" else "-"
        out.append(f"{'   ' * deep}{mark} {_md(li).strip()}")
        for x in li.find_all(["ul", "ol"], recursive=False):
            out += _rows(x, deep + 1)
    return out


def _table(node):
    rows = [[_md(c).strip().replace("|", "\\|").replace("\n", " ") for c in tr.find_all(["td", "th"], recursive=False)]
            for tr in node.find_all("tr")]
    wide = max(len(r) for r in rows)
    rows = [r + [""] * (wide - len(r)) for r in rows]
    lines = ["| " + " | ".join(r) + " |" for r in rows]
    return "\n".join([lines[0], "|" + " --- |" * wide, *lines[1:]])


def markdown(html):
    out = []
    for c in BeautifulSoup(html or "", "html.parser").find_all(True, recursive=False):
        if c.name in HEADINGS:
            out.append(f"{'#' * int(c.name[1])} {_md(c).strip()}")
        elif c.name in ("ul", "ol"):
            out.append("\n".join(_rows(c)))
        elif c.name == "table":
            out.append(_table(c))
        elif c.name == "blockquote":
            out.append("\n".join("> " + line for p in c.find_all(True, recursive=False)
                                 for line in [_md(p).strip(), ""])[:-3])
        else:
            out.append(LINE.sub(r"\1\\\2", _md(c).strip()))
    return "\n\n".join(b for b in out if b.strip()) + "\n"


def _front(value):
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ") + '"'


def as_markdown(title, description, html):
    head = f"---\ntitle: {_front(title)}\ndescription: {_front(description)}\n---\n\n" if title or description else ""
    return head + markdown(html)


def as_html(title, description, html):
    return (f'<!doctype html>\n<html>\n<head>\n<meta charset="utf-8">\n<title>{escape(title)}</title>\n'
            f'<meta name="description" content="{escape(description)}">\n<style>{STYLE}</style>\n</head>\n<body>\n'
            f"{html}\n</body>\n</html>\n")


# Word opens HTML as .doc
def as_word(title, description, html):
    top = "".join(f"<p><strong>{name}:</strong> {escape(value)}</p>\n"
                  for name, value in (("Title", title), ("Description", description)) if value)
    return ('<html xmlns:o="urn:schemas-microsoft-com:office:office" xmlns:w="urn:schemas-microsoft-com:office:word">\n'
            f'<head>\n<meta charset="utf-8">\n<title>{escape(title)}</title>\n<style>{STYLE}</style>\n</head>\n<body>\n'
            f"{top}{html}\n</body>\n</html>\n")


KINDS = {"md": (as_markdown, "text/markdown"), "html": (as_html, "text/html"), "doc": (as_word, "application/msword")}


def _spans(line, allowed):
    line = escape(line, quote=False)

    def link(m):
        href = safe_href(m[2].replace("&amp;", "&"))
        if not href or (allowed is not None and href.rstrip("/") not in allowed):
            return m[1]
        return f'<a href="{escape(href)}">{m[1]}</a>'

    line = LINK.sub(link, line.replace("`", ""))
    return ITALIC.sub(r"<em>\1</em>", BOLD.sub(r"<strong>\1</strong>", line))


# AI text, known links only
def from_markdown(source, allowed=None):
    allowed = None if allowed is None else {a.rstrip("/") for a in allowed}
    out, para, items, table = [], [], [], []

    def flush():
        if para:
            out.append(f"<p>{' '.join(para)}</p>")
        if items:
            tag = items[0][0]
            out.append(f"<{tag}>{''.join(f'<li>{x}</li>' for _, x in items)}</{tag}>")
        if table:
            out.append("<table>" + "".join("<tr>" + "".join(f"<{'td' if n else 'th'}>{c}</{'td' if n else 'th'}>"
                                                            for c in row) + "</tr>"
                                           for n, row in enumerate(table)) + "</table>")
        para.clear(), items.clear(), table.clear()

    for line in str(source or "").replace("\r", "").split("\n"):
        bare = line.strip()
        head, item = HEAD.match(bare), ITEM.match(line)
        if not bare or bare.startswith("```") or re.fullmatch(r"[-*_]{3,}", bare):
            flush()
        elif head:
            flush()
            out.append(f"<h{len(head[1])}>{_spans(head[2], allowed)}</h{len(head[1])}>")
        elif bare.startswith("|") and bare.count("|") > 1:
            if para or items:
                flush()
            if not re.fullmatch(r"[\s|:-]+", bare):
                table.append([_spans(c.strip(), allowed) for c in bare.strip("|").split("|")])
        elif item:
            tag = "ul" if item[2] else "ol"
            if para or table or (items and items[0][0] != tag):
                flush()
            items.append((tag, _spans(item[4], allowed)))
        else:
            if items or table:
                flush()
            para.append(_spans(bare.removeprefix("> "), allowed))
    flush()
    return clean("".join(out))
