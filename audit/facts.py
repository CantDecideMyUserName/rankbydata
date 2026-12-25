import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import timedelta
from urllib.parse import urlsplit

from django.db.models import Max, OuterRef, Subquery, Sum

from competitors import fetch, links
from competitors.fetch import Robots, normalize_url
from competitors.models import LinkTarget, MonitoredPage, PageLink, Snapshot, url_hash
from tracker.analytics.dates import data_bounds
from tracker.analytics.opps.words import page_url
from tracker.models import GscPageDay, IndexPage, IndexSetting, IndexSitemap

from . import alike, bots, schema

DAYS = 28
CHUNK = 20
# far past any limit
LONGEST = 1000
# share read before judging
READ = 0.9
PAGING = re.compile(r"[?&](page|paged|pg|p|start|offset|after|cursor)=[^&]*|/page/\d+", re.I)
DECOR = re.compile(r"\.svg$|(?:^|[/_.-])(bg|background|icons?|ico|logo|wave|pattern|texture|shape|divider|arrows?|stars?|badge|"
                   r"placeholder|spacer|pixel|blur|avatar|decor\w*)(?=[/_.-]|\d|$)", re.I)
UPLOADED = re.compile(r"(?:^|[/._-])(uploads?|media|wp-content|files|photos?|cdn)(?=[/._-]|$)", re.I)
NOINDEX = {"noindex", "googlebot:noindex"}
STALE = timedelta(days=9)


@dataclass(slots=True)
class Page:
    pk: int
    url: str
    status: int = None
    to: str = ""
    removed: bool = False
    # below only for pages read
    read: bool = False
    full: bool = False
    title: str = ""
    description: str = ""
    canonical: str = ""
    noindex: bool = False
    h1: list = field(default_factory=list)
    headings: int = 0
    words: int = 0
    chars: int = 0
    sketch: tuple = ()
    hreflang: list = field(default_factory=list)
    broken_schema: bool = False
    missing: list = field(default_factory=list)
    no_alt: list = field(default_factory=list)
    named: set = field(default_factory=set)
    never: set = field(default_factory=set)
    images: int = 0
    http: list = field(default_factory=list)


def is_noindex(robots):
    return not NOINDEX.isdisjoint(p.strip() for p in (robots or "").split(","))


def _http(snap):
    out, seen = [], set()
    rows = [(r[0], r[1], "link") for r in snap.links] + [(r[0], r[1], "picture") for r in snap.images]
    for address, text, what in rows:
        if address.startswith("http://") and address not in seen:
            seen.add(address)
            out.append((address, text, what))
    return out


def _fill(page, snap):
    page.read, page.full = True, snap.version > 1
    page.title, page.description = snap.title[:LONGEST], snap.meta_description[:LONGEST]
    page.canonical = snap.canonical
    page.h1 = [text[:LONGEST] for tag, text in snap.headings if tag == "h1"]
    page.headings = len(snap.headings)
    page.words, page.chars = len(snap.main_text.split()), len(snap.main_text)
    page.sketch = alike.sketch(snap.main_text)
    if not page.full:
        return
    page.noindex = is_noindex(snap.robots)
    page.hreflang = [tuple(r) for r in snap.hreflang]
    page.broken_schema, page.missing = schema.read(snap.schema)
    page.named = {address for address, text in snap.images if text}
    page.no_alt = sorted({address for address, text in snap.images if not text} - page.named)
    page.never = {address for address, text in snap.images if text is None}
    page.images = len({address for address, _ in snap.images})
    page.http = _http(snap)


class Facts:
    def __init__(self, site, own, run):
        self.site, self.own, self.run = site, own, run
        self.why = {}
        self.rules = own.scope_rules()
        self._pages()
        self._robots()
        self._clicks()
        self._sitemap()
        self._links()

    def in_scope(self, url):
        return self.own.in_scope(url, self.rules["patterns"])

    def _pages(self):
        last = Snapshot.objects.filter(page=OuterRef("pk")).order_by("-fetched_at", "-id").values("pk")[:1]
        rows = self.own.pages.filter(is_file=False, last_status__isnull=False).annotate(snap=Subquery(last))
        self.pages, snaps = {}, {}
        for pk, url, status, to, removed, snap in rows.values_list(
                "pk", "url", "last_status", "last_redirect_to", "removed_at", "snap"):
            if not self.in_scope(url):
                continue
            page = self.pages[url] = Page(pk, url, status, to if to != url else "", removed is not None)
            if snap and status == 200 and not page.to and not page.removed:
                snaps[snap] = page
        ids = list(snaps)
        for i in range(0, len(ids), CHUNK):
            for snap in Snapshot.objects.filter(pk__in=ids[i:i + CHUNK]):
                _fill(snaps[snap.pk], snap)
        self.read = [p for p in self.pages.values() if p.read]
        if not any(p.full for p in self.read):
            self.why["fields"] = "fields"

    def _robots(self):
        self.rules_text = None
        page = MonitoredPage.objects.filter(competitor=self.own, is_file=True).first()
        if page is None:
            self.why["robots"] = "robots"
            return
        if (page.last_status or 500) >= 500:
            self.why["robots"] = "robots_failed"
            return
        snap = page.latest_snapshot()
        self.rules_text = snap.main_text if snap and page.last_status == 200 else ""
        self.robots, self.rules_url = Robots.parse(self.rules_text), page.url
        home = host(self.own.home_url)
        self.asked = {normalize_url(self.own.home_url) or self.own.home_url,
                      *(p.url for p in self.pages.values() if not p.removed and host(p.url) == home)}
        self.bots = bots.read(self.rules_text, self.asked)

    def blocked(self, url):
        return self.rules_text is not None and not self.robots.can_fetch(url, "Googlebot")

    def _clicks(self):
        self.clicks, self.start, self.end = {}, None, None
        if not self.site.gsc_property:
            self.why["clicks"] = "clicks"
            return
        first, through = data_bounds(self.site)
        if first is None:
            self.why["clicks"] = "clicks"
            return
        self.start, self.end = through - timedelta(days=DAYS - 1), through
        rows = (GscPageDay.objects.filter(site=self.site, date__gte=self.start, date__lte=self.end).order_by()
                .values_list("page").annotate(c=Sum("clicks"), i=Sum("impressions")))
        for url, clicks, impressions in rows:
            url = normalize_url(page_url(url)) or url
            old = self.clicks.get(url, (0, 0))
            self.clicks[url] = (old[0] + clicks, old[1] + impressions)

    def traffic(self, url):
        return self.clicks.get(url, (0, 0))

    def _sitemap(self):
        self.sitemap = {}
        read = IndexSitemap.objects.filter(site=self.site, selected=True)
        setting = IndexSetting.objects.filter(site=self.site).first()
        newest = read.aggregate(m=Max("last_fetched"))["m"]
        if setting is None or newest is None or newest < self.run.finished - STALE:
            self.why["sitemap"] = "sitemap"
            return
        if read.exclude(last_error="").exists() or read.filter(last_status__isnull=True).exists():
            self.why["sitemap"] = "sitemap_failed"
            return
        for url in IndexPage.objects.filter(site=self.site, active=True).values_list("url", flat=True):
            url = normalize_url(url)
            if url and self.in_scope(url):
                self.sitemap[url] = True
        # cut at the page limit
        self.sitemap_whole = len(self.sitemap) < setting.max_pages

    def _links(self):
        read, total = links.pages_read(self.own)
        if not total or read < READ * total:
            self.why["links"] = "links"
        self.targets = {t.url_hash: t for t in LinkTarget.objects.filter(competitor=self.own).values_list(
            "url", "url_hash", "internal", "state", "status", "reason", "redirect_to", "hops", "page_id", named=True)}
        self._behind()

    # folders linked from page 2
    def _behind(self):
        lists = {PAGING.sub("", t.url).split("?")[0].rstrip("/") for t in self.targets.values()
                 if t.internal and not t.page_id and t.state != LinkTarget.BROKEN and PAGING.search(t.url)}
        self.paged, self.lost_list = set(), False
        if not lists:
            return
        used, starts = Counter(), defaultdict(list)
        rows = PageLink.objects.filter(page__competitor=self.own, removed_at=None, target__internal=True)
        for page, url in rows.values_list("page__url", "target__url").iterator(chunk_size=5000):
            used[url] += 1
            if page.rstrip("/") in lists:
                starts[page.rstrip("/")].append(url)
        for urls in starts.values():
            # a menu is on every page
            self.paged |= {folder(u) for u in urls if used[u] < len(self.read) / 2 and not PAGING.search(u)}
        self.lost_list = len(lists) > len(starts)

    def target(self, url):
        return self.targets.get(url_hash(url))

    # ok, gone, moved or None
    def state(self, url):
        page = self.pages.get(url)
        if page is not None:
            if page.removed or page.status in links.BROKEN_CODES:
                return "gone", page.status, ""
            if page.to or page.status in fetch.REDIRECT_CODES:
                return "moved", page.status, page.to
            return ("ok", page.status, "") if page.status == 200 else (None, page.status, "")
        t = self.target(url)
        if t is not None and t.state in (LinkTarget.OK, LinkTarget.BROKEN, LinkTarget.REDIRECT):
            return {LinkTarget.OK: "ok", LinkTarget.BROKEN: "gone", LinkTarget.REDIRECT: "moved"}[t.state], t.status, \
                t.redirect_to
        return None, None, ""

    # Google may list it by itself
    def listed(self, page):
        return (page.read and not page.noindex and not self.blocked(page.url)
                and (not page.canonical or page.canonical == page.url))


def folder(url):
    return urlsplit(url).path.rstrip("/").rsplit("/", 1)[0]


def host(url):
    return (urlsplit(url).hostname or "").removeprefix("www.")
