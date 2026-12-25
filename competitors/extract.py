import gc
import hashlib
import json
import re
import time
import warnings
from dataclasses import dataclass, field
from functools import cached_property

from bs4 import BeautifulSoup, CData, MarkupResemblesLocatorWarning, NavigableString, Tag
from soupsieve import SelectorSyntaxError

from . import conf, hidden
from .diff import mark
from .text import SPACE_BEFORE_PUNCT, clean_text, countdown, is_currency, is_noise_line, was_noise_line

# 2 hidden fields, 3 whole lists, 4 prices
VERSION = 4
HIDDEN = ("robots", "hreflang", "schema", "social", "images", "links", "word_count", "version")
STORED = {"schema": 2000, "social": 200, "hreflang": 1000, "images": 2000, "links": 5000}
MAX_TAGS = 120_000
MAX_DEPTH = 5000
MAX_SECONDS = 8
# addresses and link texts read
MAX_CHARS = 20_000_000
# lists stored per page
MAX_STORED = 800_000
MAX_LINK_HEADER = 64 * 1024
MAX_HEADER_LINKS = 500
RELATION = re.compile(r';\s*rel\s*=\s*(?:"([^"]*)"|([^\s;,]+))', re.I)

DROP_TAGS = ["script", "style", "noscript", "iframe", "svg", "template", "object", "embed", "canvas"]
BLOCK_TAGS = {
    "address", "article", "aside", "blockquote", "br", "dd", "details", "div", "dl", "dt",
    "fieldset", "figcaption", "figure", "footer", "form", "h1", "h2", "h3", "h4", "h5", "h6",
    "header", "hr", "li", "main", "nav", "ol", "option", "p", "pre", "section", "summary",
    "table", "tbody", "tfoot", "thead", "ul", "button", "label", "select",
}
CELL_BLOCKS = sorted(BLOCK_TAGS - {"br"})
# table row marker
ROW_MARK = "\ue000"
# never in a page
BREAK = "\ufdd0"
PRE_END = object()
HEADING_TAGS = ["h1", "h2", "h3", "h4", "h5", "h6"]
# as get_text reads them
TEXT_TYPES = {str, NavigableString, CData}
LARGE_PAGE = 500_000


class TooComplex(Exception):
    pass


class Budget:
    def __init__(self):
        self.end, self.room = time.thread_time() + MAX_SECONDS, MAX_CHARS

    def tick(self, chars=0):
        self.room -= chars
        if self.room < 0:
            raise TooComplex("size")
        if time.thread_time() > self.end:
            raise TooComplex("time")


class Soup(BeautifulSoup):
    def reset(self):
        self.pushed = 0
        self.nodes_left, self.steps_left = conf.get("MAX_NODES"), conf.get("MAX_STEPS")
        super().reset()

    def pushTag(self, tag):
        super().pushTag(tag)
        self.pushed += 1
        if self.pushed > MAX_TAGS or len(self.tagStack) > MAX_DEPTH:
            raise TooComplex("tags")

    def _spend(self):
        self.nodes_left -= 1
        # each one climbs its parents
        self.steps_left -= len(self.tagStack)
        if self.nodes_left < 0 or self.steps_left < 0:
            raise TooComplex("tags")

    def handle_starttag(self, *args, **kwargs):
        self._spend()
        return super().handle_starttag(*args, **kwargs)

    def object_was_parsed(self, *args, **kwargs):
        self._spend()
        return super().object_was_parsed(*args, **kwargs)


@dataclass
class Extracted:
    title: str = ""
    meta_description: str = ""
    canonical: str = ""
    headings: list = field(default_factory=list)
    main_text: str = ""
    robots: str = ""
    hreflang: list = field(default_factory=list)
    schema: list = field(default_factory=list)
    social: list = field(default_factory=list)
    images: list = field(default_factory=list)
    links: list = field(default_factory=list)
    word_count: int = 0
    version: int = VERSION
    crawl: list = field(default_factory=list)
    anchors: list = field(default_factory=list)
    redirect_to: str = ""
    # as version 2 read it
    old_canonical: str = ""
    raw: str = ""

    @property
    def content_hash(self):
        return content_hash(self.title, self.meta_description, self.canonical, self.headings, self.main_text)

    # as version 3 read it
    @cached_property
    def old_text(self):
        lines = [line for line, row in _raw_lines(self.raw.replace(BREAK, "\n"), "\n") if row or not was_noise_line(line)]
        return "\n".join(lines)[: conf.get("MAX_TEXT_CHARS")]

    # lists are cut here, compared in full
    def hidden(self):
        out = {name: getattr(self, name) for name in HIDDEN}
        out["rest"], room = {}, MAX_STORED
        for name, most in STORED.items():
            kept = 0
            for row in out[name][:most]:
                size = len(row) if isinstance(row, str) else sum(map(len, row))
                if size > room:
                    break
                room -= size
                kept += 1
            if len(out[name]) > kept:
                out["rest"][name] = [mark(name, row) for row in out[name][kept:]]
                out[name] = out[name][:kept]
        return out


def content_hash(title, meta_description, canonical, headings, main_text):
    payload = json.dumps([title, meta_description, canonical, headings, main_text], ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _drop(tags):
    # one by one is slow
    gone = {id(tag) for tag in tags}
    for parent in {id(tag.parent): tag.parent for tag in tags if tag.parent is not None}.values():
        parent.contents = [item for item in parent.contents if id(item) not in gone]
    for tag in tags:
        tag.parent = None
        tag.decompose()


def _with_blocks(node, tick):
    found = set()
    for tag in node.find_all(CELL_BLOCKS):
        tick()
        for parent in tag.parents:
            if id(parent) in found:
                break
            found.add(id(parent))
    return found


def _page_text(node, tick=lambda: None):
    out, split, with_blocks, pre = [], set(), _with_blocks(node, tick), 0
    todo = node.contents[::-1]
    while todo:
        item = todo.pop()
        if item is PRE_END:
            pre -= 1
        elif not isinstance(item, Tag):
            if type(item) in TEXT_TYPES:
                out.append(item.replace("\n", BREAK) if pre else item)
        else:
            tick()
            if item.name == "tr":
                cells = item.find_all(["td", "th"], recursive=False)
                if not any(id(c) in with_blocks for c in cells):
                    text = " | ".join(t for t in (clean_text(c.get_text(" ")) for c in cells) if t)
                    if text:
                        out.append("%s%s%s%s" % (BREAK, ROW_MARK, text, BREAK))
                    continue
                # layout table, cells stay blocks
                split.update(id(c) for c in cells)
            if item.name in BLOCK_TAGS or id(item) in split:
                out.append(BREAK)
                todo.append(BREAK)
            if item.name == "pre":
                pre += 1
                todo.append(PRE_END)
            todo.extend(reversed(item.contents))
    return " ".join(out)


def _raw_lines(raw, end=BREAK):
    for text in raw.split(end):
        line = SPACE_BEFORE_PUNCT.sub(r"\1", clean_text(text.replace(ROW_MARK, " ")))
        if line:
            yield line, text.lstrip().startswith(ROW_MARK)


def _text_lines(raw):
    found, kept, priced = list(_raw_lines(raw)), [], False
    runs_down = countdown([line for line, _ in found])
    for i, (line, row) in enumerate(found):
        beside = [found[j][0] for j in (i - 1, i + 1) if 0 <= j < len(found)]
        noise = is_noise_line(line)
        # the sign may have its own block
        priced = noise and any(c.isdigit() for c in line) and (priced or any(map(is_currency, beside)))
        if i not in runs_down and (row or priced or not noise):
            kept.append(line)
    return kept


def _headings(body, tick=lambda: None):
    found, words, inside = [], [], 0
    todo = body.contents[::-1]
    while todo:
        tick()
        item = todo.pop()
        if isinstance(item, list):
            item[2] = len(words)
            inside -= 1
        elif isinstance(item, Tag):
            if item.name in HEADING_TAGS:
                found.append([item.name, len(words), None])
                todo.append(found[-1])
                inside += 1
            todo.extend(reversed(item.contents))
        elif inside and type(item) in TEXT_TYPES:
            text = clean_text(item)
            if text:
                words.append(text)
    out, room, longest = [], conf.get("MAX_HEADING_CHARS"), conf.get("MAX_FIELD_CHARS")
    for name, start, end in found:
        text = " ".join(words[start:end])[:min(room, longest)]
        if text:
            out.append([name, text])
            room -= len(text)
        if room <= 0 or len(out) >= conf.get("MAX_HEADINGS"):
            break
    return out


def _pick_main(soup):
    main = soup.find("main") or soup.find(attrs={"role": "main"})
    if main:
        return main
    articles = soup.find_all("article")
    if len(articles) == 1:
        return articles[0]
    return soup.body or soup


def _select(soup, selectors):
    for sel in selectors:
        try:
            yield from soup.select(sel)
        except (SelectorSyntaxError, ValueError, NotImplementedError):
            continue


def _header_canonical(header, url):
    header, at = (header or "")[:MAX_LINK_HEADER], 0
    for _ in range(MAX_HEADER_LINKS):
        start = header.find("<", at)
        end = header.find(">", start)
        if start < 0 or end < 0:
            break
        at = header.find("<", end)
        at = len(header) if at < 0 else at
        relation = RELATION.search(header, end + 1, at)
        if relation and "canonical" in (relation.group(1) or relation.group(2)).lower().split():
            return hidden.address(header[start + 1:end], url)
    return ""


def extract(html, url, selectors=(), charset=None, want_links=False, robots_header="", link_header=""):
    if len(html) > LARGE_PAGE:
        # the page before may linger
        gc.collect()
    budget = Budget()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", MarkupResemblesLocatorWarning)
        soup = Soup(html, "html.parser", from_encoding=charset if isinstance(html, bytes) else None)
    budget.tick()
    out, longest = Extracted(), conf.get("MAX_FIELD_CHARS")
    title_tag = soup.find("title")
    if title_tag:
        out.title = clean_text(title_tag.get_text())[:longest]
    for meta in soup.find_all("meta"):
        if (meta.get("name") or "").lower() == "description":
            out.meta_description = clean_text(meta.get("content"))[:longest]
            break
    base_tag = soup.find("base", href=True)
    base = base_tag and hidden.address(base_tag["href"], url) or url
    for link in soup.find_all("link", href=True):
        rel = link.get("rel") or []
        rel = rel if isinstance(rel, list) else rel.split()
        if "canonical" in [r.lower() for r in rel]:
            out.canonical, out.old_canonical = (hidden.address(link["href"], at)[:longest] for at in (base, url))
            break
    out.canonical = out.canonical or _header_canonical(link_header, url)
    if want_links:
        seen = set()
        for a in soup.find_all("a", href=True):
            rel = a.get("rel") or []
            if "nofollow" in [r.lower() for r in rel]:
                continue
            target = hidden.address(a["href"], base)
            budget.tick(len(target))
            if target and target not in seen:
                seen.add(target)
                out.crawl.append(target)
    skip = {id(tag): tag for tag in _select(soup, selectors)}
    out.robots, out.social, out.hreflang = hidden.head(soup, base, robots_header, budget.tick)
    out.schema = hidden.schema(soup, skip)
    out.images = hidden.images(soup, _pick_main(soup), base, skip, budget.tick)
    budget.tick()
    _drop(soup.find_all(DROP_TAGS))
    out.anchors, out.links = hidden.links(soup, _pick_main(soup), base, skip, budget.tick)
    for sel in selectors:
        _drop(list(_select(soup, [sel])))
    out.headings = _headings(soup.body or soup, budget.tick)
    out.raw = _page_text(_pick_main(soup), budget.tick)
    text = "\n".join(_text_lines(out.raw))
    out.main_text = text[: conf.get("MAX_TEXT_CHARS")]
    out.word_count = len(out.main_text.split())
    return out
