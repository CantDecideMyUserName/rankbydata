import re
from html import escape
from urllib.parse import urlsplit

from bs4 import BeautifulSoup, NavigableString, Tag

MAX_CHARS = 600_000
DEPTH = 40
HEADINGS = ("h1", "h2", "h3", "h4", "h5", "h6")
# dropped with everything inside
DROP = frozenset("script style noscript template iframe frame object embed applet svg math canvas audio video form input "
                 "button select textarea option datalist link meta base head title map dialog portal".split())
BLOCK = frozenset("html body p div section article header footer main aside nav figure figcaption address dl dt dd pre hr "
                  "details summary fieldset legend center caption hgroup search menu".split())
SAME = {"strong": "strong", "b": "strong", "em": "em", "i": "em"}
SCHEMES = ("http", "https", "mailto")
SPACE = re.compile(r"\s+")
# browsers skip these in schemes
HIDDEN = re.compile(r"[\x00-\x20\x7f-\xa0\u200b-\u200f\u2028-\u202e\u2060\ufeff]")
EDGE_BREAKS = re.compile(r"^(?:<br>|\s)+|(?:<br>|\s)+$")


def safe_href(value):
    value = HIDDEN.sub("", str(value or "")).replace("\\", "/")
    if not value or len(value) > 2000:
        return ""
    if value[0] in "/#?":
        return "" if value.startswith("//") else value
    try:
        parts = urlsplit(value)
    except ValueError:
        return ""
    if parts.scheme.lower() not in SCHEMES or (parts.scheme.lower() != "mailto" and not parts.netloc):
        return ""
    return value


def _words(node):
    # comments, scripts: other types
    return escape(SPACE.sub(" ", str(node)), quote=False) if type(node) is NavigableString else ""


def _inline(node, depth=0):
    out = []
    for c in node.children:
        if not isinstance(c, Tag):
            out.append(_words(c))
        elif c.name in DROP:
            continue
        elif depth > DEPTH:
            out.append(escape(_flat(c), quote=False))
        elif c.name == "br":
            out.append("<br>")
        elif c.name == "a" and safe_href(c.get("href")):
            inner = _inline(c, depth + 1)
            out.append(f'<a href="{escape(safe_href(c.get("href")))}">{inner}</a>' if inner.strip() else inner)
        elif c.name in SAME:
            inner = _inline(c, depth + 1)
            out.append(f"<{SAME[c.name]}>{inner}</{SAME[c.name]}>" if inner.strip() else inner)
        else:
            space = " " if c.name in BLOCK or c.name in ("li", "td", "th", "tr") else ""
            out.append(space + _inline(c, depth + 1) + space)
    return "".join(out)


def _flat(node):
    out, todo = [], [node]
    while todo:
        c = todo.pop()
        if type(c) is NavigableString:
            out.append(str(c))
        elif isinstance(c, Tag) and c.name not in DROP:
            todo += reversed(c.contents)
    return " ".join(out)


def _tidy(html):
    return EDGE_BREAKS.sub("", SPACE.sub(" ", html))


def _has_text(html):
    return bool(re.sub(r"<[^>]*>|&nbsp;|\s", "", html))


# not the lists inside them
def _nearest(node):
    out, todo = [], [node]
    while todo:
        c = todo.pop()
        if c.name in ("ul", "ol"):
            out.append(c)
        else:
            todo += [x for x in reversed(c.contents) if isinstance(x, Tag)]
    return out


def _list(node, depth):
    rows = []
    for c in node.children:
        if not isinstance(c, Tag) or c.name in DROP:
            continue
        if c.name in ("ul", "ol"):
            inner = _list(c, depth + 1) if depth < DEPTH else ""
            if inner and rows:
                rows[-1] += inner
            elif inner:
                rows.append(inner)
            continue
        nested = _nearest(c) if depth < DEPTH else []
        for x in nested:
            x.extract()
        inner = _tidy(_inline(c)) + "".join(_list(x, depth + 1) for x in nested)
        if _has_text(inner):
            rows.append(inner)
    return f"<{node.name}>{''.join(f'<li>{r}</li>' for r in rows)}</{node.name}>" if rows else ""


def _table(node):
    out = []
    for row in node.find_all("tr"):
        if row.find_parent("table") is not node:
            continue
        cells = [(c.name, _tidy(_inline(c))) for c in row.find_all(["td", "th"], recursive=False)]
        if any(_has_text(html) for _, html in cells):
            out.append("<tr>" + "".join(f"<{name}>{html}</{name}>" for name, html in cells) + "</tr>")
    return f"<table><tbody>{''.join(out)}</tbody></table>" if out else ""


def _is_block(node):
    return node.name in BLOCK or node.name in HEADINGS or node.name in ("ul", "ol", "table", "blockquote")


def _walk(node, out, depth=0):
    run = []

    def flush():
        html = _tidy("".join(run))
        run.clear()
        if _has_text(html):
            out.append(f"<p>{html}</p>")

    for c in node.children:
        if not isinstance(c, Tag):
            run.append(_words(c))
        elif c.name in DROP:
            continue
        elif depth > DEPTH:
            run.append(escape(_flat(c), quote=False))
        elif c.name in HEADINGS:
            flush()
            html = _tidy(_inline(c).replace("<br>", " "))
            if _has_text(html):
                out.append(f"<{c.name}>{html}</{c.name}>")
        elif c.name in ("ul", "ol", "table"):
            flush()
            out.append(_table(c) if c.name == "table" else _list(c, 0))
        elif c.name == "blockquote":
            flush()
            inner = []
            _walk(c, inner, depth + 1)
            if inner:
                out.append(f"<blockquote>{''.join(inner)}</blockquote>")
        elif _is_block(c) or c.find(_is_block):
            flush()
            _walk(c, out, depth + 1)
        elif c.name == "br":
            run.append("<br>")
        else:
            # keep the tag itself
            shell = BeautifulSoup("", "html.parser").new_tag("span")
            c.replace_with(shell)
            shell.append(c)
            run.append(_inline(shell))
    flush()


# rebuilt with known tags only
def clean(html):
    soup = BeautifulSoup(str(html or "")[:MAX_CHARS], "html.parser")
    out = []
    _walk(soup, out)
    return "\n".join(b for b in out if b)


# [(tag, text, html)]
def blocks(html):
    soup, out = BeautifulSoup(html or "", "html.parser"), []

    def add(tag, node):
        text = SPACE.sub(" ", node.get_text(" " if tag == "tr" else "")).strip()
        if text:
            out.append((tag, text, node.decode_contents()))

    def row(node, level):
        inner = [x for x in node.find_all(["ul", "ol"], recursive=False)]
        for x in inner:
            x.extract()
        add("li", node)
        for x in inner:
            for li in x.find_all("li", recursive=False):
                row(li, level + 1)

    for c in soup.find_all(True, recursive=False):
        if c.name in ("ul", "ol"):
            for li in c.find_all("li", recursive=False):
                row(li, 0)
        elif c.name == "table":
            for tr in c.find_all("tr"):
                cells = [SPACE.sub(" ", x.get_text()).strip() for x in tr.find_all(["td", "th"], recursive=False)]
                out.append(("tr", " | ".join(cells), ""))
        elif c.name == "blockquote":
            for p in c.find_all(True, recursive=False):
                add("blockquote", p)
        else:
            for br in c.find_all("br"):
                br.replace_with(" ")
            add(c.name, c)
    return out


def text(html):
    return "\n".join(t for _, t, _ in blocks(html))


def words(html):
    return sum(any(c.isalnum() for c in w) for w in text(html).split())


def hrefs(html):
    return [a["href"] for a in BeautifulSoup(html or "", "html.parser").find_all("a", href=True)]
