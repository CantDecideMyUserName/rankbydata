import io
import zlib
from urllib.parse import urlsplit

from defusedxml import ElementTree
from defusedxml.common import DefusedXmlException

from . import conf, fetch
from .fetch import normalize_url

SKIP_EXTENSIONS = (
    ".pdf", ".jpg", ".jpeg", ".png", ".gif", ".webp", ".svg", ".avif", ".ico", ".zip", ".gz",
    ".mp4", ".mp3", ".webm", ".mov", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".csv",
    ".css", ".js", ".json", ".xml", ".txt", ".rss", ".woff", ".woff2", ".ttf", ".exe", ".dmg",
)
BOM = b"\xef\xbb\xbf"
ROOTS = ("urlset", "sitemapindex")
MAX_DEPTH = 3
TRANSPORT = {fetch.TIMEOUT, fetch.CONNECTION, fetch.SERVER_ERROR, fetch.RATE_LIMITED}


class NotSitemap(Exception):
    pass


def is_page_url(url):
    return not urlsplit(url).path.lower().endswith(SKIP_EXTENSIONS)


def gunzip(data, limit):
    d = zlib.decompressobj(47)
    out = d.decompress(data, limit + 1)
    if len(out) > limit:
        raise ValueError("too large")
    return out


def _local(tag):
    return tag.rsplit("}", 1)[-1].lower() if isinstance(tag, str) else ""


def _xml_locs(data):
    root = kind = None
    events = ElementTree.iterparse(io.BytesIO(data), events=("start", "end"), forbid_dtd=True)
    for event, elem in events:
        name = _local(elem.tag)
        if root is None:
            if name not in ROOTS:
                raise NotSitemap(name)
            root, kind = elem, name
        elif event == "end" and name in ("url", "sitemap"):
            loc = next((c.text for c in elem if _local(c.tag) == "loc" and c.text), None)
            if loc:
                yield kind == "sitemapindex", loc.strip()
            root.clear()


def iter_sitemap(data):
    data = data.lstrip()
    if data.startswith(BOM):
        data = data[len(BOM):].lstrip()
    if not data.startswith(b"<"):
        for line in data.decode("utf-8", "replace").splitlines():
            if line.strip().startswith("http"):
                yield False, line.strip()
        return
    try:
        yield from _xml_locs(data)
    except (ElementTree.ParseError, DefusedXmlException, UnicodeError) as exc:
        raise NotSitemap(str(exc)) from exc


def parse_sitemap(data):
    children, pages = [], []
    for is_child, loc in iter_sitemap(data):
        (children if is_child else pages).append(loc)
    return children, pages


class Discovery:
    def __init__(self, fetcher, competitor_hosts, accept=None, known=(), limit=None):
        self.fetcher = fetcher
        self.hosts = set(competitor_hosts)
        self.accept = accept or (lambda url: True)
        self.known = known
        self.limit = limit
        self.failures = []
        self.sitemaps_read = 0
        self.errored = False
        self.incomplete = False
        self.listed = set()
        self.new = []
        self.extra = 0
        self._new = set()

    @property
    def found(self):
        return len(self.listed) + len(self.new) + self.extra

    @property
    def complete(self):
        return not (self.errored or self.incomplete or self.extra)

    def _same_site(self, url):
        return url and urlsplit(url).hostname in self.hosts

    def _add(self, url):
        if not self._same_site(url) or not self.accept(url):
            return
        if url in self.known:
            self.listed.add(url)
        elif url not in self._new:
            if self.limit is not None and len(self.new) >= self.limit:
                self.extra += 1
                return
            self._new.add(url)
            self.new.append(url)

    def _fail(self, url, reason):
        self.failures.append({"url": url, "reason": reason})

    def _fetch_sitemap(self, url, report):
        limit = conf.get("SITEMAP_MAX_BYTES")
        result = self.fetcher.get(url, max_bytes=limit)
        if result.error in TRANSPORT or result.status == 429 or result.status >= 500:
            self.errored = True
            self._fail(url, result.error or "http %s" % result.status)
            return None
        if result.error or result.status != 200:
            if report and result.status not in (404, 410):
                self._fail(url, result.error or "http %s" % result.status)
            return None
        data = result.content
        if data[:2] == b"\x1f\x8b":
            try:
                data = gunzip(data, limit)
            except (ValueError, zlib.error):
                if report:
                    self._fail(url, "bad sitemap")
                return None
        return data

    def _read(self, url, depth, report, queue, seen_maps):
        data = self._fetch_sitemap(url, report)
        if data is None:
            return False
        got = False
        try:
            for is_child, loc in iter_sitemap(data):
                got = True
                loc = normalize_url(loc, url)
                if not is_child:
                    self._add(loc)
                elif not self._same_site(loc) or loc in seen_maps:
                    continue
                elif depth >= MAX_DEPTH:
                    self.incomplete = True
                else:
                    queue.append((loc, depth + 1))
        except NotSitemap:
            if report or got:
                self._fail(url, "bad sitemap")
            if not got:
                return False
            self.incomplete = True
        self.sitemaps_read += 1
        return True

    def from_sitemaps(self, home_url):
        host = urlsplit(home_url).hostname
        rp = self.fetcher.robots.get(host)
        listed = [normalize_url(u) for u in (rp.site_maps() if rp else [])]
        queue = [(u, 0) for u in listed if self._same_site(u)]
        fallback = normalize_url("/sitemap.xml", home_url)
        read_any = tried_fallback = False
        seen_maps = set()
        while True:
            if not queue:
                if read_any or tried_fallback or fallback in seen_maps:
                    break
                tried_fallback = True
                if not self.fetcher.allowed(fallback):
                    break
                queue = [(fallback, 0)]
            url, depth = queue.pop(0)
            if url in seen_maps:
                continue
            if len(seen_maps) >= conf.get("MAX_SITEMAPS"):
                self.incomplete = True
                break
            seen_maps.add(url)
            report = not (tried_fallback and url == fallback)
            if self._read(url, depth, report, queue, seen_maps):
                read_any = True
        return self.new if read_any else None
