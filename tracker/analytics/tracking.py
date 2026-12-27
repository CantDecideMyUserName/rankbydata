import re
from bisect import bisect_right
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from datetime import timezone as dt_timezone
from urllib.parse import quote, urlencode, urlsplit

from django.db.models import F, FloatField, Q, Sum
from django.http import QueryDict
from django.urls import reverse
from django.utils import timezone

from competitors import feed
from competitors.models import Change, Competitor, MonitoredPage, Snapshot
from moved.join import Moves, moves_of
from tracker import profiles, registry
from tracker.access import name_for
from tracker.models import (
    BingPageWeek, BingSiteDay, ContentGroup, Ga4PageDay, Ga4SiteDay, Ga4SourceDay, GoogleUpdate, GscPageDay,
    GscSiteDay, Note, SavedFilter,
)
from tracker.sources import offline

from . import chance
from . import sections as gsections
from . import state as gstate
from .dates import DAY, DateRange, preset_range, short_date
from .errors import StateError
from .filters import compile_rules, url_rest, validate_rules
from .state import Filter, ViewState

WINDOWS = (7, 14, 28, 42, 56, 90)
RANGES = ("28d", "90d", "tm", "lm", "tq", "lq", "3m", "6m", "12m", "custom")
RANGE_LABELS = {"28d": "28 days", "90d": "90 days", "6m": "6 months", "tm": "This Month", "lm": "Last Month", "tq": "This Quarter",
                "lq": "Last Quarter", "3m": "3 months", "12m": "12 months", "custom": "Custom"}
KINDS = ("all", "notes", "changes", "links", "updates")
EVENTS = ("all", "content", "status", "pages")
CHANGE_SCOPES = ("all", "own")
METRICS = {"google": ("clicks", "impressions", "ctr", "position"), "bing": ("clicks", "impressions", "ctr", "position"),
           "ga4": ("sessions", "engaged", "eng_rate", "key_events", "revenue")}
DEFAULT_METRIC = {"google": "clicks", "bing": "clicks", "ga4": "sessions"}
METRIC_LABELS = {"clicks": "Clicks", "impressions": "Impressions", "ctr": "CTR", "position": "Position",
                 "sessions": "Sessions", "engaged": "Engaged Sessions", "eng_rate": "Engagement Rate",
                 "key_events": "Key Events", "revenue": "Revenue"}
PAGE_DIMS = ("page", "group", "priority")
ONLY_PAGES = "Only page and section filters apply here."
WINDOW_ERROR = "Pick one of 7, 14, 28, 42, 56 or 90 days."
MIN_DATE = date(2000, 1, 1)
EARLY = "Pick a date in 2000 or later."
MAX_PAGES = 500
MAX_BATCH = 100
MARK_ITEMS = 30
FEW_PAGES = 500
IN_ONCE = 10000
MAX_COMPARED = 400
# days beside, count expected, ignored
NEAR_GAP = 14
MIN_GAP = 10
MAX_GAP = 3
EVENT_KINDS = {"content": ("updated",), "status": ("status_change",), "pages": ("new_page", "removed")}
EVENT_OF = {k: ev for ev, kinds in EVENT_KINDS.items() for k in kinds}
KIND_LABELS = dict(Change.KIND_CHOICES)
TYPE_ORDER = {"update": 0, "note": 1, "change": 2}


@dataclass(frozen=True)
class TrackingState:
    range_id: str = "90d"
    start: date | None = None
    end: date | None = None
    window: int | None = None
    kind: str = "all"
    q: str = ""
    source: str = "google"
    metric: str = "clicks"
    filters: tuple[Filter, ...] = ()
    changes: str = "all"
    automated: bool = False
    event: str = "all"
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class Scope:
    kind: str
    pages: tuple[str, ...] = ()
    group: ContentGroup | None = None

    def label(self):
        if self.kind == "pages":
            n = len(self.pages)
            return "1 page" if n == 1 else f"{n} pages"
        if self.kind == "group" and self.group is not None:
            return self.group.name
        return "All pages"

    def json(self, limit=None):
        pages = list(self.pages if limit is None else self.pages[:limit])
        group = {"id": self.group.id, "name": self.group.name} if self.group is not None else None
        return {"kind": self.kind, "label": self.label(), "pages": pages, "group": group}


def _iso(d):
    return d.isoformat() if d else None


def _date(value):
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    try:
        return date.fromisoformat(str(value).strip()) if value else None
    except ValueError:
        return None


def _engine(source):
    from tracker.api import engine

    return engine.load(source)


def _today(today=None):
    return today or timezone.localdate()


def window_of(state, site):
    return state.window or site.tracking_window


def parse_tracking(qd, site):
    warnings = []

    def get(name):
        v = qd.get(name)
        return v.strip() if isinstance(v, str) else ""

    def pick(name, choices, default, what):
        v = get(name) or default
        if v not in choices:
            warnings.append(f"Unknown {what} {v}.")
            return default
        return v

    range_id = get("range") or "90d"
    if range_id not in RANGES:
        warnings.append(f"Unknown date range {range_id}. Showing 90 days.")
        range_id = "90d"
    start = end = None
    if range_id == "custom":
        start, end = _date(get("start")), _date(get("end"))
        if not start or not end:
            warnings.append("Custom range needs a start and end date. Showing 90 days.")
            range_id, start, end = "90d", None, None
        elif min(start, end) < MIN_DATE:
            warnings.append(f"Dates before {short_date(MIN_DATE)} are not available. "
                            f"Showing from {short_date(MIN_DATE)}.")
            start, end = max(start, MIN_DATE), max(end, MIN_DATE)
    window = None
    if get("win"):
        w = get("win")
        if w.isdigit() and int(w) in WINDOWS:
            window = int(w)
        else:
            warnings.append(f"{WINDOW_ERROR} Using {site.tracking_window} days.")
    kind = pick("kind", KINDS, "all", "type")
    source = pick("src", registry.SOURCES, "google", "source")
    metric = get("m") or DEFAULT_METRIC[source]
    if metric not in METRICS[source]:
        warnings.append(f"Unknown metric {metric}.")
        metric = DEFAULT_METRIC[source]
    eng = _engine(source)
    raws = qd.getlist("f") if hasattr(qd, "getlist") else list(qd.get("f") or [])
    filters, seen = [], set()
    for raw in raws:
        f = eng.state.parse_filter(raw)
        if f is None:
            if gstate.parse_filter(raw) is not None:
                if ONLY_PAGES not in warnings:
                    warnings.append(ONLY_PAGES)
            else:
                warnings.append(f"Filter ignored: {raw}")
            continue
        if f.dim not in PAGE_DIMS and f.dim != "saved":
            if ONLY_PAGES not in warnings:
                warnings.append(ONLY_PAGES)
            continue
        if f.raw not in seen:
            seen.add(f.raw)
            filters.append(f)
    return TrackingState(
        range_id=range_id, start=start, end=end, window=window, kind=kind, q=" ".join(get("q").split())[:200],
        source=source, metric=metric, filters=tuple(filters),
        changes=pick("changes", CHANGE_SCOPES, "all", "change filter"), automated=get("auto") == "1",
        event=pick("ev", EVENTS, "all", "event"), warnings=tuple(warnings),
    )


def tracking_query(state, site):
    pairs = []
    if state.range_id != "90d":
        pairs.append(("range", state.range_id))
    if state.range_id == "custom":
        pairs += [("start", state.start.isoformat()), ("end", state.end.isoformat())]
    if state.window and state.window != site.tracking_window:
        pairs.append(("win", str(state.window)))
    if state.kind != "all":
        pairs.append(("kind", state.kind))
    if state.q:
        pairs.append(("q", state.q))
    if state.source != "google":
        pairs.append(("src", state.source))
    if state.metric != DEFAULT_METRIC[state.source]:
        pairs.append(("m", state.metric))
    pairs += [("f", f.raw) for f in state.filters]
    if state.changes != "all":
        pairs.append(("changes", state.changes))
    if state.automated:
        pairs.append(("auto", "1"))
    if state.event != "all":
        pairs.append(("ev", state.event))
    return urlencode(pairs, quote_via=quote)


def preset_dates(range_id, today):
    if range_id == "90d":
        return DateRange(today - timedelta(days=89), today)
    return preset_range(range_id, today)


def tracking_range(state, today=None):
    t = _today(today)
    if state.range_id == "custom" and state.start and state.end:
        a, b = sorted((state.start, state.end))
        b = min(b, t)
        return DateRange(min(a, b), b)
    rid = state.range_id if state.range_id in RANGES and state.range_id != "custom" else "90d"
    return preset_dates(rid, t)


def test_windows(start, end, days):
    e = end if end and end > start else start
    return DateRange(start - timedelta(days=days - 1), start), DateRange(e + DAY, e + timedelta(days=days))


def note_scope(note):
    if note.scope == "pages":
        return Scope("pages", tuple(note.page_list()))
    if note.scope == "group" and note.content_group_id:
        return Scope("group", group=note.content_group)
    return Scope("site")


def verdict(change, sure=True):
    better = change.get("better") if change and sure else None
    return "neutral" if better is None else "positive" if better else "negative"


def verdict_text(v, metric):
    label = METRIC_LABELS.get(metric, metric)
    if v == "positive":
        return f"Change positive for {label}"
    if v == "negative":
        return f"Change negative for {label}"
    return f"No clear change for {label}"


def wait_text(days):
    return f"Tracking data, please wait {days} day{'' if days == 1 else 's'}."


def _num(v, nd=2):
    if v is None:
        return None
    r = round(float(v), nd)
    return int(r) if r == int(r) else r


def metrics_of(source, agg):
    if source == "ga4":
        s, e, k, r = agg if agg is not None else (0, 0, 0, 0)
        s, e = int(round(s or 0)), int(round(e or 0))
        return {"sessions": s, "engaged": e, "eng_rate": round(e / s, 4) if s else None,
                "key_events": _num(k or 0), "revenue": _num(r or 0)}
    return gsections.metrics_of(agg)


def change_of(source, cur, prev, metric):
    if source == "ga4":
        from .ga4.sections import change as ga4_change

        return ga4_change(cur, prev, metric)
    return gsections.change(cur, prev, metric)


def _add(store, key, vals):
    a = store.get(key)
    if a is None:
        store[key] = list(vals)
    else:
        for n, v in enumerate(vals):
            a[n] += v


def _sum(days, rng):
    total = None
    d = rng.start
    while d <= rng.end:
        a = days.get(d)
        if a is not None:
            if total is None:
                total = [0] * len(a)
            for n, v in enumerate(a):
                total[n] += v
        d += DAY
    return total


def _bounds(site, source):
    if source == "google":
        from .dates import data_bounds
    elif source == "bing":
        from .bing.context import data_bounds
    else:
        from .ga4.context import data_bounds
    earliest, through = data_bounds(site)
    return (earliest, through) if earliest else (None, None)


def _tail_of(rest):
    path, mark, query = rest.split("#", 1)[0].partition("?")
    return path.rstrip("/") + mark + query


def page_key(url):
    # one page, however it is written
    url = url.split("#", 1)[0]
    rest = url_rest(url)
    host = url[:len(url) - len(rest)].rpartition("://")[2].lower().removeprefix("www.")
    return host + _tail_of(rest)


def path_key(url):
    return _tail_of(url_rest(url)).lower()


def page_forms(url):
    rest = page_key(url)
    host, slash, path = rest.partition("/")
    path, mark, query = (slash + path).partition("?")
    return [f"{s}://{w}{host}{path}{e}{mark}{query}" for s in ("https", "http") for w in ("", "www.") for e in ("", "/")]


class PageIndex:
    # finds a page under any form of its address
    def __init__(self, source, pages, redirects=None):
        self.source, self.redirects = source, redirects or Moves(())
        self.pages = pages if isinstance(pages, dict) else dict.fromkeys(pages)
        # old addresses lead there
        olds = {old: None for old, new in self.redirects.to.items() if new in self.pages}
        self.known = {**self.pages, **olds} if olds else self.pages
        self._marks = self._paths = None

    @staticmethod
    def _by(key, pages):
        out = {}
        for p in pages:
            out.setdefault(key(p), []).append(p)
        return out

    def find(self, items):
        out = []
        for i in items:
            if self.source == "ga4" or i.startswith("/"):
                if self._paths is None:
                    self._paths = self._by(path_key, self.known)
                out += self._paths.get(path_key(i), ())
            else:
                if self._marks is None:
                    self._marks = self._by(page_key, (p for p in self.pages if "#" in p))
                out += [f for f in page_forms(i) if f in self.known]
                out += self._marks.get(page_key(i), ())
        return tuple(dict.fromkeys(map(self.redirects.name, out)))


def group_page_pred(site, source, group):
    rules = [r for r in (group.rules or []) if isinstance(r, dict) and r.get("field") == "page"]
    if not rules or validate_rules(rules):
        return None
    _, pp = compile_rules(rules)
    if source == "google":
        name = moves_of(site).name
        return lambda p: pp(name(p))
    if source != "ga4":
        return pp
    domain = site.domain
    return lambda p: p.startswith("/") and pp(f"https://{domain}{p}")


def spread_out(size):
    # the biggest, and the rest at even steps
    # "(not set)" is no page
    names = sorted((p for p, n in size.items() if n and p[:1] != "("), key=lambda p: (-size[p], p))
    half = MAX_COMPARED // 2
    rest = names[half:]
    step = max(1, len(rest) / half)
    return names[:half] + [rest[int(n * step)] for n in range(min(half, len(rest)))]


def biggest(names, sizes):
    # these stand for the rest
    return sorted(names, key=lambda n: (-sizes.get(n, 0), n))[:chance.MAX_SET]


class WindowData:
    def __init__(self, site, source, user=None, only=None):
        self.site, self.source, self.user, self.only = site, source, user, only
        self.label = registry.LABELS[source]
        self.connected = registry.connected(site, source)
        self.earliest, self.through = _bounds(site, source) if self.connected else (None, None)
        self.lo = self.hi = None
        self.redirects = moves_of(site) if source == "google" else Moves(())
        self._site = self._pos = self._pages = self._moves = self._past = None
        self.memo = {}

    @property
    def has_data(self):
        return self.earliest is not None

    def need(self, lo, hi):
        if self.lo is not None and lo >= self.lo and hi <= self.hi:
            return
        if self.lo is not None:
            lo, hi = min(lo, self.lo), max(hi, self.hi)
        self.lo, self.hi = lo, hi
        self._site = self._pos = self._pages = self._moves = None
        self.memo = {}

    def site_days(self):
        if self._site is None:
            site, lo, hi = self.site, self.lo, self.hi
            days = {}
            if self.source == "google":
                for d, c, i, p in GscSiteDay.objects.filter(site=site, date__gte=lo, date__lte=hi).values_list(
                        "date", "clicks", "impressions", "position"):
                    _add(days, d, (c, i, p * i, i))
            elif self.source == "bing":
                for d, c, i in BingSiteDay.objects.filter(site=site, date__gte=lo, date__lte=hi).values_list(
                        "date", "clicks", "impressions"):
                    _add(days, d, (c, i, 0.0, 0))
                self._pos = {}
                for w, p, i in BingPageWeek.objects.filter(site=site, week__gte=lo, week__lte=hi).values_list(
                        "week", "position", "impressions"):
                    if p and p > 0:
                        _add(self._pos, w, (p * i, i))
            else:
                model = Ga4SiteDay if Ga4SiteDay.objects.filter(site=site).exists() else Ga4SourceDay
                for d, s, e, k, r in model.objects.filter(site=site, date__gte=lo, date__lte=hi).values_list(
                        "date", "sessions", "engaged", "key_events", "revenue"):
                    _add(days, d, (s, e, k or 0, r or 0))
            self._site = days
        return self._site

    def _page_query(self, model, col):
        qs = model.objects.filter(site=self.site, **{f"{col}__gte": self.lo, f"{col}__lte": self.hi})
        if self.only is None:
            return [qs]
        return self._some_pages(model, col, sorted(self.only))

    def _some_pages(self, model, col, names):
        names = self.redirects.reach(names)
        qs = model.objects.filter(site=self.site, **{f"{col}__gte": self.lo, f"{col}__lte": self.hi})
        if len(names) <= FEW_PAGES:
            # by day and page the index finds each row
            days = [self.lo + n * DAY for n in range((self.hi - self.lo).days + 1)]
            return [model.objects.filter(site=self.site, **{f"{col}__in": days}, page__in=names)]
        return [qs.filter(page__in=names[n:n + IN_ONCE]) for n in range(0, len(names), IN_ONCE)]

    def page_rows(self):
        if self._pages is None:
            pages, name = {}, self.redirects.name
            if self.source == "google":
                for qs in self._page_query(GscPageDay, "date"):
                    it = qs.values_list("page", "date", "clicks", "impressions", "position")
                    for p, d, c, i, pos in it.iterator(chunk_size=20000):
                        _add(pages.setdefault(name(p), {}), d, (c, i, pos * i, i))
            elif self.source == "bing":
                for qs in self._page_query(BingPageWeek, "week"):
                    it = qs.values_list("page", "week", "clicks", "impressions", "position")
                    for p, d, c, i, pos in it.iterator(chunk_size=20000):
                        ok = pos is not None and pos > 0
                        _add(pages.setdefault(p, {}), d, (c, i, pos * i if ok else 0.0, i if ok else 0))
            else:
                for qs in self._page_query(Ga4PageDay, "date"):
                    it = qs.values_list("page", "date", "sessions", "engaged", "key_events", "revenue")
                    for p, d, s, e, k, r in it.iterator(chunk_size=20000):
                        _add(pages.setdefault(p, {}), d, (s, e, k or 0, r or 0))
            self._pages = pages
        return self._pages

    def _summed(self, names):
        # many pages: the database adds them up by day
        out = {}
        if self.source == "ga4":
            for qs in self._some_pages(Ga4PageDay, "date", names):
                for d, *v in qs.order_by().values_list("date").annotate(
                        s=Sum("sessions"), e=Sum("engaged"), k=Sum("key_events"), r=Sum("revenue")):
                    _add(out, d, tuple(x or 0 for x in v))
            return out
        weight = F("position") * F("impressions")
        if self.source == "google":
            for qs in self._some_pages(GscPageDay, "date", names):
                for d, c, i, w in qs.order_by().values_list("date").annotate(
                        c=Sum("clicks"), i=Sum("impressions"), w=Sum(weight, output_field=FloatField())):
                    _add(out, d, (c, i, w, i))
            return out
        known = Q(position__gt=0)
        for qs in self._some_pages(BingPageWeek, "week", names):
            for d, *v in qs.order_by().values_list("week").annotate(
                    c=Sum("clicks"), i=Sum("impressions"), w=Sum(weight, filter=known, output_field=FloatField()),
                    n=Sum("impressions", filter=known)):
                _add(out, d, tuple(x or 0 for x in v))
        return out

    # filter showing these numbers
    def raws(self, scope):
        def new(page):
            forms = page_forms(page if "://" in page else f"https://{self.site.domain}{page}")
            return next((self.redirects.name(f) for f in forms if f in self.redirects.to), page)

        if scope.kind == "pages" and self.redirects:
            scope = Scope("pages", tuple(dict.fromkeys(map(new, scope.pages))))
        return scope_raws(scope)

    def names(self, scope):
        if self.only is not None and scope.kind == "pages":
            return scope.pages
        key = ("names", scope.kind, scope.pages, scope.group.id if scope.group else None)
        if key not in self.memo and scope.kind == "pages":
            if "index" not in self.memo:
                self.memo["index"] = PageIndex(self.source, self.page_rows(), self.redirects)
            self.memo[key] = self.memo["index"].find(scope.pages)
        if key not in self.memo:
            match = group_page_pred(self.site, self.source, scope.group)
            out = []
            for p in self.page_rows():
                try:
                    if match(p):
                        out.append(p)
                except StateError:
                    pass
            self.memo[key] = tuple(out)
        return self.memo[key]

    def scope_days(self, scope):
        key = ("scope", scope.kind, scope.pages, scope.group.id if scope.group else None)
        if key in self.memo:
            return self.memo[key]
        if scope.kind == "site":
            out = self.site_days()
        elif self.only is not None and len(scope.pages) > FEW_PAGES:
            out = self._summed(sorted(scope.pages))
        else:
            out, rows = {}, self.page_rows()
            for p in self.names(scope):
                for d, vals in rows.get(p, {}).items():
                    _add(out, d, vals)
        self.memo[key] = out
        return out

    def moves(self):
        if self._moves is None:
            pages = self.page_rows()
            if len(pages) > MAX_COMPARED:
                size = {p: sum(v[0] for v in days.values()) for p, days in pages.items()}
                pages = {p: pages[p] for p in spread_out(size)}
            rows = ((p, d, v) for p, days in pages.items() for d, v in days.items())
            self._moves = chance.Moves(rows, self.lo, self.hi, changed_pages(self), self.earliest)
        return self._moves

    def past(self):
        if self.lo is not None and self.lo <= self.earliest:
            return self
        if self._past is None:
            self._past = WindowData(self.site, self.source, self.user)
            self._past.need(self.earliest, self.through)
        return self._past

    def gaps(self, weekly=False):
        # days the source left out
        key = ("gaps", weekly)
        if key not in self.memo:
            if weekly:
                rows = BingPageWeek.objects.filter(site=self.site, week__gte=self.lo, week__lte=self.hi)
                seen = dict(rows.order_by().values_list("week").annotate(Sum("impressions")))
            else:
                seen = {d: v[0 if self.source == "ga4" else 1] for d, v in self.site_days().items()}
            step, days, out = (7 if weekly else 1) * DAY, sorted(seen), []
            for a, b in zip(days, days[1:]):
                n = (b - a) // step - 1
                if n < 1:
                    continue
                near = [seen.get(d - k * step, 0) for d, way in ((a, 1), (b, -1)) for k in range(0, way * NEAR_GAP, way)]
                # quiet sites have empty days
                if sum(near) / len(near) * n >= MIN_GAP:
                    out += [a + k * step for k in range(1, n + 1)]
            self.memo[key] = out
        return self.memo[key]

    def missing(self, rng, weekly=False):
        return sum(d in rng for d in self.gaps(weekly)) * (7 if weekly else 1)

    def earlier(self, before, after):
        # earlier moves of this same site
        data, scope, out, end = self.past(), Scope("site"), [], before.end
        while len(out) < 26:
            a = DateRange(end - timedelta(days=after.days - 1), end)
            b = DateRange(a.start - timedelta(days=before.days), a.start - DAY)
            if b.start < self.earliest:
                break
            if data.missing(DateRange(b.start, a.end)) <= MAX_GAP:
                out.append((data.agg(scope, b), data.agg(scope, a), b.days, a.days))
            end -= timedelta(days=7)
        return out

    def compare(self, scope, metric, before, after, moves=None, shifts=chance.SHIFTS, big=None):
        b, a = self.agg(scope, before), self.agg(scope, after)
        swing, got = 1.0, None
        k = chance.COUNTS.get(metric)
        if k is not None and not self.weekly(scope):
            days = self.scope_days(scope)
            swing = chance.spread([days.get(before.start + n * DAY, (0, 0, 0))[k] for n in range(before.days)])
        if scope.kind == "site":
            got = chance.by_itself(metric, b, a, before, after, self.earlier(before, after), swing)
            how = "site" if got else "guess"
            got = got or chance.alone(metric, b, a, before, after, chance.usual_drift(after.days), swing)
            return {**chance.judged(got), "how": how, "before": b, "after": a}
        names = frozenset(self.names(scope))
        moves = moves or self.moves()
        if scope.kind == "pages" and len({path_key(p) for p in scope.pages[:MAX_PAGES]}) == 1:
            long, prior = (r and self.agg(scope, r)[0] for r in moves.past(before))
            got = moves.one(metric, b, a, before, after, long, prior, swing, names, shifts)
        elif names:
            rows = self.page_rows()
            top = biggest(names, big) if big else sorted(names)
            spans = [[r.start + n * DAY for n in range(r.days)] for r in (before, after)]
            parts = [[sum(v[d][0] for d in days if d in v) for days in spans] for v in (rows.get(n, {}) for n in top)]
            got = moves.many(metric, parts, b, a, before, after, names, shifts)
        how = "pages" if got else "guess"
        got = got or chance.alone(metric, b, a, before, after, None, swing)
        return {**chance.judged(got), "how": how, "before": b, "after": a}

    def weekly(self, scope):
        return self.source == "bing" and scope.kind != "site"

    def agg(self, scope, rng):
        agg = _sum(self.scope_days(scope), rng)
        if self.source == "bing" and scope.kind == "site":
            self.site_days()
            pos = _sum(self._pos or {}, rng)
            agg = list(agg) if agg else [0, 0, 0.0, 0]
            if pos:
                agg[2], agg[3] = pos[0], pos[1]
        return tuple(agg) if agg is not None else (0, 0, 0, 0)

    def total(self, scope, rng):
        return metrics_of(self.source, self.agg(scope, rng))

    def series(self, scope, lo, hi, metric):
        days = self.scope_days(scope)
        values, d = [], lo
        while d <= hi:
            ok = self.earliest <= d <= self.through
            values.append(metrics_of(self.source, days.get(d))[metric] if ok else None)
            d += DAY
        if self.weekly(scope):
            values = [None] * len(values)
            _fill_weeks(values, lo, days, self, metric)
        elif self.source == "bing" and metric == "position":
            values = [None] * len(values)
            _fill_weeks(values, lo, {w: [0, 0, pw, pi] for w, (pw, pi) in (self._pos or {}).items()}, self, metric)
        return values


# a link or two moves nothing
def that_count(changes):
    return changes.exclude(triage_label=Change.AUTOMATED).exclude(kind=Change.LINKS, severity=Change.MINOR)


def sort_of(item):
    return "links" if item.get("kind") == Change.LINKS else item["type"] + "s"


def changed_pages(data, changes=None, notes=None, match=None):
    # pages edited in this range
    site, lo = data.site, data.lo
    if changes is None:
        since, _ = _local_bounds(lo, lo)
        qs = Change.objects.filter(competitor__site=site, competitor__is_own_site=True, detected_at__gte=since)
        changes = change_items(site, that_count(qs))
    if notes is None:
        qs = Note.objects.filter(site=site).exclude(scope="site").filter(Q(date__gte=lo) | Q(end_date__gte=lo))
        notes = [note_item(n) for n in qs.select_related("content_group")]
    total = MonitoredPage.objects.filter(competitor__site=site, competitor__is_own_site=True, is_file=False,
                                         removed_at__isnull=True).count()
    out = {}
    for x in changes + notes:
        n = x["change"]["pages"] if x["change"] else 0
        # an edit of most pages hits all alike
        x["_wide"] = x["_scope"].kind == "site" or (n > 1 and n * 2 >= total)
        if x["_wide"]:
            continue
        for p in match(x) if match else data.names(x["_scope"]):
            out.setdefault(p, []).append(_date(x["date"]))
    return {p: sorted(days) for p, days in out.items()}


def _fill_weeks(values, lo, weeks, data, metric):
    # week dated F shown on F-6..F
    for w, agg in weeks.items():
        v = metrics_of(data.source, agg)[metric]
        for k in range(7):
            d = w - timedelta(days=k)
            i = (d - lo).days
            if 0 <= i < len(values) and data.earliest <= d <= data.through:
                values[i] = v


def _filter_objs(source, raws):
    eng = _engine(source)
    out = []
    for raw in raws:
        f = eng.state.parse_filter(raw)
        if f is not None:
            out.append(f)
    return out


def dashboard_url(site, source, start, end, metric, raws=()):
    eng = _engine(source)
    st = ViewState(range_id="custom", start=start, end=max(end, start), compare="off",
                   metrics=(metric,), filters=tuple(_filter_objs(source, raws)))
    qs = eng.state.state_to_query(st)
    return reverse(registry.PAGE_URL[source], args=[site.domain]) + ("?" + qs if qs else "")


def scope_raws(scope):
    if scope.kind == "pages" and scope.pages:
        if len(scope.pages) == 1:
            return [f"page:equals:{scope.pages[0]}"]
        return ["page:any:" + "\n".join(scope.pages)]
    if scope.kind == "group" and scope.group is not None:
        return [f"group:{scope.group.id}"]
    return []


def _engine_chart(site, source, filters, rng, metric, user):
    eng = _engine(source)
    st = ViewState(range_id="custom", start=rng.start, end=rng.end, granularity="day", compare="off",
                   metrics=(metric,), filters=tuple(filters))
    with offline.no_live():
        ctx = eng.context.build_context(site, st, user=user)
        if ctx.range.start < rng.start:
            # Bing snaps to whole weeks
            ctx.range = DateRange(rng.start, ctx.range.end)
            wk = ctx.memo.get("weekly")
            if wk and wk[0].start < rng.start:
                ctx.memo["weekly"] = (DateRange(rng.start, wk[0].end), *wk[1:])
        return eng.sections.chart(ctx)


def _engine_totals(source, out):
    cur = (out.get("totals") or {}).get("cur") or {}
    return {m: cur.get(m) for m in METRICS[source]}


def _engine_fill(values, lo, out, metric, data, rng):
    for b, v in zip(out.get("buckets") or [], ((out.get("series") or {}).get("cur") or {}).get(metric) or []):
        d, e = _date(b["start"]), _date(b["end"])
        while d <= e:
            i = (d - lo).days
            if 0 <= i < len(values) and data.earliest <= d <= data.through and d in rng:
                values[i] = v
            d += DAY


def _vec(source, totals):
    if source == "ga4":
        return tuple(totals.get(m) or 0 for m in ("sessions", "engaged", "key_events", "revenue"))
    i = totals.get("impressions") or 0
    return totals.get("clicks") or 0, i, (totals.get("position") or 0) * i, i if totals.get("position") else 0


def sure_moves(data, scope, before, after, prev, cur, filters):
    # more than chance, each metric
    out = {}
    for m in METRICS[data.source]:
        if filters:
            got = chance.judged(chance.alone(m, _vec(data.source, prev), _vec(data.source, cur), before, after,
                                             chance.usual_drift(after.days)))
        else:
            got = data.compare(scope, m, before, after, shifts=(0,))
        out[m] = (got["move"] > (got["usual"] or 0)) if got["p"] <= chance.SURE else None
    return out


def so_far(start, end, through, earliest, base, total):
    # whole weeks keep weekdays equal
    n = (through - end).days // 7 * 7
    if n < 7 or start - timedelta(days=n - 1) < earliest:
        return None
    before, after = test_windows(start, end, n)
    a, b = total(before), total(after)
    if not a or not b or not a.get(base):
        return None
    return {"days": n, "before": {"start": _iso(before.start), "end": _iso(before.end)},
            "after": {"start": _iso(after.start), "end": _iso(after.end)}, "before_totals": a, "after_totals": b}


def seo_test(site, scope, start, end, days, source="google", metric="clicks", filters=(), today=None,
             data=None, user=None):
    if metric not in METRICS[source]:
        metric = DEFAULT_METRIC[source]
    data = data if data is not None and data.source == source else WindowData(site, source, user)
    before, after = test_windows(start, end, days)
    e = end if end and end > start else start
    out = {"state": "no_data", "wait_days": None, "message": None, "source": source, "metric": metric,
           "window": days, "before": {"start": _iso(before.start), "end": _iso(before.end)},
           "after": {"start": _iso(after.start), "end": _iso(after.end)}, "before_totals": None,
           "after_totals": None, "change": None, "verdicts": None, "verdict": None, "series": None,
           "dashboard_url": None}
    if not data.connected:
        out["message"] = f"{data.label} is not connected for this site."
        return out
    if not data.has_data:
        out["message"] = f"No {data.label} data for this site yet."
        return out
    through = data.through
    out["dashboard_url"] = dashboard_url(site, source, before.start, min(after.end, through), metric,
                                         [f.raw for f in filters] if filters else data.raws(scope))
    short = "Not enough historical data." if before.start < data.earliest else None
    if not filters and scope.kind == "group" and group_page_pred(site, source, scope.group) is None:
        out["message"] = short or "This group has no page rules."
        return out
    values = [None] * ((after.end - before.start).days + 1)
    series = {"start": _iso(before.start), "values": values, "event_index": (start - before.start).days,
              "end_index": (e - before.start).days, "granularity": "day"}
    if filters:
        bwin, awin = DateRange(before.start, min(before.end, through)), DateRange(after.start, min(after.end, through))
        try:
            bout = aout = None
            if before.start <= through:
                bout = _engine_chart(site, source, filters, bwin, metric, user)
            if after.start <= through:
                aout = _engine_chart(site, source, filters, awin, metric, user)
        except StateError as err:
            out["message"] = str(err)
            return out
        gone = (bout or {}).get("unavailable") or (aout or {}).get("unavailable")
        if gone:
            out["message"] = gone.get("message") or "Not enough data."
            return out
        for o, win in ((bout, bwin), (aout, awin)):
            if o:
                _engine_fill(values, before.start, o, metric, data, win)
                if (o.get("range") or {}).get("granularity") != "day":
                    series["granularity"] = "week"
        prev = _engine_totals(source, bout) if bout else metrics_of(source, None)
        cur = _engine_totals(source, aout) if aout else None

        def total_of(rng):
            got = _engine_chart(site, source, filters, rng, metric, user)
            return None if got.get("unavailable") else _engine_totals(source, got)
    else:
        data.need(before.start, after.end)
        prev = data.total(scope, before)
        cur = data.total(scope, after) if after.end <= through else None

        def total_of(rng):
            return data.total(scope, rng)
        series["values"] = data.series(scope, before.start, after.end, metric)
        if data.weekly(scope):
            series["granularity"] = "week"
    out["series"] = series
    # no days yet is not zero
    out["before_totals"] = prev if before.start <= through else None
    if short:
        out["message"] = short
        return out
    base = "sessions" if source == "ga4" else "impressions"
    # before window still filling: wait
    if before.end <= through and not prev.get(base):
        out["message"] = "Not enough data."
        return out
    if after.end > through:
        wait = (after.end - through).days
        out.update(state="waiting", wait_days=wait, message=wait_text(wait))
        out["so_far"] = so_far(start, e, through, data.earliest, base, total_of)
        return out
    changes = {m: change_of(source, cur[m], prev[m], m) for m in METRICS[source]}
    sure = sure_moves(data, scope, before, after, prev, cur, filters)
    verdicts = {m: verdict(c, sure[m] is not None and sure[m] == c["better"]) for m, c in changes.items()}
    out.update(state="complete", message=verdict_text(verdicts[metric], metric), after_totals=cur,
               change=changes, verdicts=verdicts, verdict=verdicts[metric])
    return out


def saved_filter(site, f, user):
    qs = SavedFilter.objects.filter(pk=int(f.value)).filter(Q(site=site) | Q(site__isnull=True))
    if user is not None:
        qs = qs.filter(user=user) if getattr(user, "is_authenticated", False) else qs.none()
    sf = qs.first()
    if sf is None:
        raise StateError("Saved filter not found.", raw=f.raw)
    return sf


def expand_page_filters(site, source, filters, user=None, warnings=None):
    eng = _engine(source)
    out = []
    for f in filters:
        if f.dim in PAGE_DIMS:
            out.append(f)
        elif f.dim == "saved":
            sf = saved_filter(site, f, user)
            for raw in QueryDict(sf.params).getlist("f"):
                x = eng.state.parse_filter(raw)
                if x is not None and x.dim in PAGE_DIMS:
                    out.append(x)
                elif warnings is not None and ONLY_PAGES not in warnings:
                    warnings.append(ONLY_PAGES)
    return out


def page_predicate(site, source, page_filters, user=None, rng=None):
    if not page_filters:
        return None
    eng = _engine(source)
    compiled = eng.filters.compile_filters(site, page_filters, user, rng)
    if source == "ga4":
        preds = [a.tests["page"] for a in compiled.atoms if "page" in a.tests]
    else:
        preds = [compiled.page] if compiled.page is not None else []

    def test(p):
        try:
            return all(t(p) for t in preds)
        except StateError:
            return False

    return test


class Visibility:
    def __init__(self, site, source, filters, rng, user=None, page_filters=None):
        self.site, self.source, self.rng, self.user = site, source, rng, user
        if page_filters is None:
            page_filters = expand_page_filters(site, source, filters, user)
        self.filters = page_filters
        self.active = bool(page_filters)
        self.pred = page_predicate(site, source, page_filters, user, rng) if self.active else None
        self.groups = {int(f.value) for f in page_filters if f.dim == "group"}
        self._uni = None
        self._index = None

    def universe(self):
        if self._uni is None:
            site, r = self.site, self.rng
            if self.source == "google":
                qs = GscPageDay.objects.filter(site=site, date__gte=r.start, date__lte=r.end)
            elif self.source == "bing":
                qs = BingPageWeek.objects.filter(site=site, week__gte=r.start, week__lte=r.end)
            else:
                qs = Ga4PageDay.objects.filter(site=site, date__gte=r.start, date__lte=r.end)
            self._uni = list(qs.order_by().values_list("page", flat=True).distinct())
        return self._uni

    def resolve(self, items):
        if self.source == "ga4":
            from .ga4.state import to_path

            return [to_path(i) for i in items]
        if self._index is None:
            self._index = PageIndex(self.source, self.universe())
        out = []
        for i in items:
            out += self._index.find([i]) or [i if "://" in i else f"https://{self.site.page_host}{i}"]
        return out

    def __call__(self, note):
        if not self.active:
            return True
        scope = note_scope(note)
        if scope.kind == "pages":
            return any(self.pred(p) for p in self.resolve(scope.pages))
        if scope.kind == "group":
            if scope.group.id in self.groups:
                return True
            gp = group_page_pred(self.site, self.source, scope.group)
            if gp is None:
                return False
            for p in self.universe():
                try:
                    if gp(p) and self.pred(p):
                        return True
                except StateError:
                    return False
        return False


def _notes_qs(site, start, end):
    return (Note.objects.filter(site=site, date__lte=end).filter(Q(date__gte=start) | Q(end_date__gte=start))
            .select_related("content_group", "author"))


def note_visible(site, note, filters, source, rng, user=None):
    return Visibility(site, source, filters, rng, user)(note)


def notes_in_range(site, start, end, filters=(), source="google", user=None, visibility=None):
    vis = visibility or Visibility(site, source, filters, DateRange(start, end), user)
    shown, hidden = [], 0
    for n in _notes_qs(site, start, end):
        if vis(n):
            shown.append(n)
        else:
            hidden += 1
    return shown, hidden


def updates_in_range(start, end):
    return list(GoogleUpdate.objects.filter(start__gte=start, start__lte=end))


def updates_during(start, end):
    return list(GoogleUpdate.objects.filter(Q(end__isnull=True) | Q(end__gte=start), start__lte=end))


def update_json(u):
    return {"id": u.id, "external_id": u.external_id, "name": u.name, "kind": u.kind, "start": _iso(u.start),
            "end": _iso(u.end), "url": u.url, "description": u.description}


def _stamp(dt):
    return dt.astimezone(dt_timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if dt else None


def note_json(note, viewer=None):
    scope = note_scope(note)
    return {"id": note.id, "date": _iso(note.date), "end_date": _iso(note.end_date), "title": note.title,
            "description": note.description, "scope": note.scope, "scope_label": scope.label(),
            "pages": note.page_list(), "group": note.content_group_id,
            "author": name_for(viewer, note.author),
            "created": _stamp(note.created), "updated": _stamp(note.updated)}


def _path_label(url):
    parts = urlsplit(url)
    if not parts.netloc:
        return url
    return (parts.path or "/") + (f"?{parts.query}" if parts.query else "")


def _local_bounds(start, end):
    tz = timezone.get_current_timezone()
    return (timezone.make_aware(datetime.combine(start, time.min), tz),
            timezone.make_aware(datetime.combine(end + DAY, time.min), tz))


def content_changes(site, start, end, own_only=False, automated=False, event="all", with_words=True):
    lo, hi = _local_bounds(start, end)
    qs = Change.objects.filter(competitor__site=site, detected_at__gte=lo, detected_at__lt=hi)
    if own_only:
        qs = qs.filter(competitor__is_own_site=True)
    if not automated:
        qs = qs.exclude(triage_label=Change.AUTOMATED)
    if event in EVENT_KINDS:
        qs = qs.filter(kind__in=EVENT_KINDS[event])
    items = change_items(site, qs)
    if with_words:
        fill_snapshots(items)
    return items


# ids of a menu edit
def _addresses(ids):
    ids, out = list(ids), {}
    for i in range(0, len(ids), 500):
        out.update(MonitoredPage.objects.filter(pk__in=ids[i:i + 500]).values_list("pk", "url"))
    return out


def change_items(site, qs):
    comps = {c.id: c for c in Competitor.objects.filter(site=site)}
    rows = list(qs.order_by("id").values_list(
        "id", "competitor_id", "page__url", "kind", "detected_at", "triage_label", "triage_summary", "sitewide_group",
        "check_run_id", "before_id", "after_id", "detail", "severity", "broken_links", "page__is_file", "pages",
        "page_ids"))
    names = _addresses({i for r in rows for i in r[16]})
    singles, groups = [], {}
    for r in rows:
        if r[7]:
            groups.setdefault((r[8], r[7]), []).append(r)
        else:
            singles.append([r])
    return [_change_item(site, comps[rs[0][1]], rs, names) for rs in singles + list(groups.values())]


def _change_item(site, comp, rows, names):
    first = rows[0]
    cid, kind, summary = first[0], first[3], first[6] or ""
    when = max(r[4] for r in rows)
    urls = [r[2] for r in rows]
    # one row may stand for many pages
    n, ids = sum(r[15] for r in rows), [i for r in rows for i in r[16]]
    if ids:
        urls = list(dict.fromkeys(urls + [names[i] for i in ids if i in names]))
    detail = first[11] or {}
    status = redirect = None
    if kind == Change.STATUS_CHANGE:
        st, rd = detail.get("status") or [], detail.get("redirect_to") or []
        status = st[1] if len(st) > 1 else None
        redirect = rd[1] if len(rd) > 1 else None
    # where old addresses lead
    to = dict.fromkeys(u for r in rows for u in ((r[11] or {}).get("redirect_to") or [])[1:] if u)
    label = KIND_LABELS.get(kind, kind)
    is_file = first[14]
    # robots.txt covers the whole site
    scope = Scope("site") if is_file or n > len(rows) and not ids else Scope("pages", tuple(urls))
    levels = [v for v, _ in Change.SEVERITY_CHOICES]
    return {
        "id": f"change:{cid}", "type": "change", "date": _iso(timezone.localtime(when).date()), "end_date": None,
        "title": "robots.txt" if is_file else _path_label(urls[0]) if n == 1 else f"{n} pages",
        "subtitle": f"{'Your site' if comp.is_own_site else comp.name} · {label}", "kind": kind,
        "description": summary,
        "url": reverse("competitors:review", kwargs={"domain": site.domain, "pk": cid}),
        "scope": scope.json(limit=3), "note_id": None,
        "change": {"id": cid, "competitor": comp.name, "domain": comp.domain, "own_site": comp.is_own_site,
                   "kind": kind, "kind_label": label, "event": EVENT_OF.get(kind), "pages": n, "urls": urls[:3],
                   "words": None, "status": status, "redirect_to": redirect or "", "triage": first[5],
                   "summary": summary, "severity": min((r[12] for r in rows), key=levels.index),
                   "broken_links": sum(r[13] for r in rows), "is_file": is_file, "links": detail.get("links")},
        "test": None,
        "_snap": (first[9], first[10]) if n == 1 else None, "_scope": scope, "_own": comp.is_own_site,
        "_to": tuple(to) if kind == Change.STATUS_CHANGE else (),
        "_text": " ".join([summary, comp.name, comp.domain, *urls]),
    }


def fill_snapshots(items):
    ids = set()
    for it in items:
        if it.get("_snap"):
            ids.update(x for x in it["_snap"] if x)
    if not ids:
        return
    snaps = {i: (len((t or "").split()), s, r) for i, t, s, r in
             Snapshot.objects.filter(id__in=ids).values_list("id", "main_text", "http_status", "redirect_to")}
    for it in items:
        b, a = it.get("_snap") or (None, None)
        ch = it["change"]
        if b in snaps and a in snaps and b != a:
            ch["words"] = snaps[a][0] - snaps[b][0]
        if ch["kind"] == Change.STATUS_CHANGE and ch["status"] is None and a in snaps:
            ch["status"], ch["redirect_to"] = snaps[a][1], snaps[a][2] or ch["redirect_to"]


def _clean(item):
    return {k: v for k, v in item.items() if not k.startswith("_")}


def _filter_scope(site, chips, page_filters):
    groups = [f for f in page_filters if f.dim == "group"]
    if len(page_filters) == 1 and groups:
        g = ContentGroup.objects.filter(site=site, pk=int(groups[0].value)).first()
        if g is not None:
            return {"kind": "group", "label": g.name, "pages": [], "group": {"id": g.id, "name": g.name}}
    label = ", ".join(c["label"] for c in chips) or "All pages"
    return {"kind": "filter", "label": label, "pages": [], "group": None}


def _chips(site, source, filters, user):
    eng = _engine(source)
    out = []
    for f in filters:
        err = None
        try:
            page_predicate(site, source, expand_page_filters(site, source, [f], user), user, None)
        except StateError as e:
            err = str(e)
        out.append({"f": f.raw, "label": eng.filters.filter_label(site, f, user), "error": err})
    return out


def note_item(n):
    scope = note_scope(n)
    return {"id": f"note:{n.id}", "type": "note", "date": _iso(n.date), "end_date": _iso(n.end_date),
            "title": n.title, "subtitle": "Note", "kind": None, "description": n.description, "url": None,
            "scope": scope.json(), "note_id": n.id, "change": None, "test": None, "_num": n.id, "_scope": scope, "_read": n.read,
            "_text": " ".join([n.title, n.description, n.pages]), "_test": (scope, n.date, n.end_date)}


def timeline(site, state, user=None, page=1, per=50, today=None):
    today = _today(today)
    rng = tracking_range(state, today)
    window = window_of(state, site)
    source, metric = state.source, state.metric
    warnings = list(state.warnings)
    page_filters = expand_page_filters(site, source, state.filters, user, warnings)
    vis = Visibility(site, source, state.filters, rng, user, page_filters=page_filters)
    upd_scope = Scope("site")
    upd_json = upd_scope.json()
    if page_filters:
        upd_json = _filter_scope(site, _chips(site, source, state.filters, user), page_filters)
    items = []
    for u in updates_in_range(rng.start, rng.end):
        items.append({"id": f"update:{u.external_id}", "type": "update", "date": _iso(u.start), "end_date": _iso(u.end),
                      "title": u.name, "subtitle": "Google update", "kind": u.kind, "description": u.description,
                      "url": u.url, "scope": upd_json, "note_id": None, "change": None, "test": None,
                      "_num": u.id, "_text": f"{u.name} {u.description}", "_test": (upd_scope, u.start, None)})
    for n in notes_in_range(site, rng.start, rng.end, visibility=vis)[0]:
        items.append(note_item(n))
    for c in content_changes(site, rng.start, rng.end, own_only=state.changes == "own", automated=state.automated,
                             event=state.event, with_words=False):
        c["_num"] = c["change"]["id"]
        c["_test"] = (c["_scope"], _date(c["date"]), None) if c["_own"] else None
        items.append(c)
    if state.q:
        q = state.q.lower()
        items = [it for it in items if q in (it["title"] + " " + it["_text"]).lower()]
    counts = {"all": len(items), "notes": 0, "changes": 0, "links": 0, "updates": 0}
    for it in items:
        counts[sort_of(it)] += 1
    if state.kind != "all":
        items = [it for it in items if sort_of(it) == state.kind]
    items.sort(key=lambda it: (-_date(it["date"]).toordinal(), TYPE_ORDER[it["type"]], -it["_num"]))
    per = max(1, min(200, per))
    pages = max(1, -(-len(items) // per))
    page = max(1, min(page, pages))
    chunk = items[(page - 1) * per:page * per]
    fill_snapshots([it for it in chunk if it["type"] == "change"])
    data = WindowData(site, source, user)
    specs = [(it, it["_test"]) for it in chunk if it.get("_test")]
    if data.has_data and specs:
        spans = [test_windows(s[1], s[2], window) for _, s in specs]
        data.need(min(b.start for b, _ in spans), max(a.end for _, a in spans))
    for it, (scope, d, e) in specs:
        filters = page_filters if it["type"] == "update" else ()
        it["test"] = seo_test(site, scope, d, e, window, source, metric, filters=filters, data=data, user=user)
    per_date = {}
    for it in items:
        per_date[it["date"]] = per_date.get(it["date"], 0) + 1
    groups = []
    for it in chunk:
        if not groups or groups[-1]["date"] != it["date"]:
            groups.append({"date": it["date"], "count": per_date[it["date"]], "items": []})
        groups[-1]["items"].append(_clean(it))
    return {"query": tracking_query(state, site), "today": _iso(today),
            "range": {"start": _iso(rng.start), "end": _iso(rng.end), "days": rng.days}, "window": window,
            "source": source, "metric": metric, "through": _iso(data.through), "counts": counts, "page": page,
            "pages": pages, "total": len(items), "groups": groups, "warnings": warnings}


def _saved_list(site, source, user):
    if user is None or not getattr(user, "is_authenticated", False):
        return []
    eng = _engine(source)
    out = []
    for sf in SavedFilter.objects.filter(user=user).filter(Q(site=site) | Q(site__isnull=True)).select_related("site"):
        dims = [eng.state.parse_filter(r) for r in QueryDict(sf.params).getlist("f")]
        if any(f is not None and f.dim in PAGE_DIMS for f in dims):
            out.append({"id": sf.id, "name": sf.name, "site": sf.site.domain if sf.site else None,
                        "params": sf.params})
    return out


def _shown_metrics(site, source):
    no_money = source == "ga4" and not Ga4SiteDay.objects.filter(site=site, revenue__gt=0).exists()
    return [m for m in METRICS[source] if not (no_money and m == "revenue")]


def tracking_meta(site, state, user=None, today=None):
    today = _today(today)
    rng = tracking_range(state, today)
    warnings = list(state.warnings)
    presets = []
    for rid in RANGES:
        r = None if rid == "custom" else preset_dates(rid, today)
        presets.append({"id": rid, "label": RANGE_LABELS[rid], "start": _iso(r.start) if r else None,
                        "end": _iso(r.end) if r else None})
    sources = []
    for s in registry.SOURCES:
        con = registry.connected(site, s)
        earliest, through = _bounds(site, s) if con else (None, None)
        sources.append({"id": s, "label": registry.LABELS[s], "connected": con, "through": _iso(through),
                        "earliest": _iso(earliest), "metrics": _shown_metrics(site, s),
                        "default_metric": DEFAULT_METRIC[s]})
    chips = _chips(site, state.source, state.filters, user)
    try:
        expand_page_filters(site, state.source, state.filters, user, warnings)
    except StateError:
        pass
    return {
        "query": tracking_query(state, site),
        "state": {"range": state.range_id, "start": _iso(state.start), "end": _iso(state.end),
                  "win": window_of(state, site), "kind": state.kind, "q": state.q, "src": state.source,
                  "m": state.metric, "f": [f.raw for f in state.filters], "changes": state.changes,
                  "auto": state.automated, "ev": state.event},
        "today": _iso(today),
        "range": {"start": _iso(rng.start), "end": _iso(rng.end), "days": rng.days},
        "presets": presets,
        "windows": list(WINDOWS),
        "window": window_of(state, site),
        "site_window": site.tracking_window,
        "sources": sources,
        "metric_labels": dict(METRIC_LABELS),
        "groups": [{"id": g.id, "name": g.name, "priority": g.priority}
                   for g in ContentGroup.objects.filter(site=site)],
        "competitors": [{"id": c.id, "name": c.name, "domain": c.domain, "own_site": c.is_own_site}
                        for c in Competitor.objects.filter(site=site)],
        "has_automated": Change.objects.filter(competitor__site=site, triage_label=Change.AUTOMATED).exists(),
        "chips": chips,
        "saved_filters": _saved_list(site, state.source, user),
        "warnings": warnings,
    }


# addresses Google knows
def _shown_pages(vis):
    known = {}
    for p in vis.universe():
        known.setdefault(path_key(p), []).append(p)
    return lambda url: any(vis.pred(p) for p in known.get(path_key(url)) or vis.resolve([url]))


def _mark(rows):
    pk, at, kind, severity, summary, stats, detail, url, is_file = rows[0][:9]
    n = sum(r[11] for r in rows)
    title = "robots.txt" if is_file else _path_label(url) if n == 1 else f"{n} pages"
    return {"id": pk, "title": title, "kind": kind,
            "severity": min((r[3] for r in rows), key=lambda s: feed.RANK.get(s, len(feed.RANK))),
            "pages": 0 if is_file else n, "date": _iso(timezone.localdate(at)),
            "what": feed.describe(kind, summary, stats, detail)}


def page_marks(site, ctx, vis):
    lo, hi = _local_bounds(ctx.range.start, ctx.range.end)
    rows = (Change.objects.filter(competitor__site=site, competitor__is_own_site=True, detected_at__gte=lo,
                                  detected_at__lt=hi).exclude(triage_label=Change.AUTOMATED)
            .exclude(kind=Change.LINKS).order_by("id")
            .values_list("id", "detected_at", "kind", "severity", "triage_summary", "field_stats", "detail",
                         "page__url", "page__is_file", "check_run_id", "sitewide_group", "pages", "page_ids"))
    edits = {}
    for r in rows:
        edits.setdefault((r[9], r[10]) if r[10] else r[0], []).append(r)
    if vis.active and edits:
        on, kept = _shown_pages(vis), {}
        names = _addresses({i for rs in edits.values() for r in rs for i in r[12]})

        def shown(r):
            if r[12]:
                return any(on(names[i]) for i in r[12] if i in names)
            return r[8] or r[11] > 1 or on(r[7])

        for k, rs in edits.items():
            # shown pages first, they open
            rs = sorted(((not shown(r), n, r) for n, r in enumerate(rs)), key=lambda x: x[:2])
            if not rs[0][0]:
                kept[k] = [r for _, _, r in rs]
        edits = kept
    starts, days = [b.start for b in ctx.buckets], {}
    for rs in edits.values():
        item = _mark(rs)
        i = bisect_right(starts, date.fromisoformat(item["date"])) - 1
        if i >= 0:
            days.setdefault(starts[i], []).append(item)
    out = []
    for d in sorted(days):
        items = sorted(sorted(days[d], key=lambda it: (it["date"], it["id"]), reverse=True),
                       key=lambda it: feed.RANK.get(it["severity"], len(feed.RANK)))
        seen = [it["date"] for it in items]
        out.append({"date": _iso(d), "first": min(seen), "last": max(seen), "count": len(items),
                    "critical": sum(it["severity"] == Change.CRITICAL for it in items), "items": items[:MARK_ITEMS]})
    return out


def markers(site, source, ctx):
    rng = ctx.range
    vis = Visibility(site, source, ctx.state.filters, rng, ctx.user)
    notes, hidden = notes_in_range(site, rng.start, rng.end, source=source, visibility=vis)
    own = Competitor.objects.filter(site=site, is_own_site=True).values_list("pk", flat=True).first()
    return {
        "source": source,
        "range": {"start": _iso(rng.start), "end": _iso(rng.end)},
        "updates": [update_json(u) for u in updates_in_range(rng.start, rng.end)],
        "notes": [{"id": n.id, "date": _iso(n.date), "end_date": _iso(n.end_date), "title": n.title,
                   "description": n.description, "scope": n.scope, "scope_label": note_scope(n).label()}
                  for n in notes],
        "hidden_notes": hidden,
        "changes": page_marks(site, ctx, vis) if own else [],
        "own_site": own,
        "window": site.tracking_window,
    }


def _clean_pages(site, raw):
    if raw is None:
        lines = []
    elif isinstance(raw, (list, tuple)):
        lines = [str(x) if x is not None else "" for x in raw]
    elif isinstance(raw, str):
        lines = raw.replace("\r", "\n").split("\n")
    else:
        raise ValueError("Pages must be a list.")
    hosts = profiles.page_hosts(site)
    out = []
    for n, line in enumerate(lines, 1):
        item = line.strip()
        if not item:
            continue
        ok = item.startswith("/")
        if not ok and re.match(r"^https?://", item, re.I):
            host = (urlsplit(item).hostname or "").lower()
            ok = host in hosts
        if not ok:
            raise ValueError(f"Line {n} is not a page on {site.label}.")
        if item not in out:
            out.append(item)
    if not out:
        raise ValueError("Add at least one page.")
    if len(out) > MAX_PAGES:
        raise ValueError(f"Add {MAX_PAGES} pages or fewer.")
    return out


def validate_note(site, data, partial=False, today=None):
    today = _today(today)
    out = {}

    def has(k):
        return not partial or k in data

    if has("title"):
        title = data.get("title")
        title = " ".join(str(title).split()) if isinstance(title, (str, int, float)) else ""
        if not title:
            raise ValueError("Add a title.")
        if len(title) > 200:
            raise ValueError("Title must be 200 characters or fewer.")
        out["title"] = title
    if has("description"):
        desc = data.get("description")
        out["description"] = str(desc).strip() if isinstance(desc, (str, int, float)) else ""
    if has("date"):
        d = _date(data.get("date"))
        if d is None:
            raise ValueError("Pick a date.")
        if d < MIN_DATE:
            raise ValueError(EARLY)
        if d > today:
            raise ValueError("Pick a date on or before today.")
        out["date"] = d
    if has("end_date"):
        raw = data.get("end_date")
        e = None
        if raw not in (None, ""):
            e = _date(raw)
            if e is None:
                raise ValueError("Pick an end date like 2026-11-23.")
            if e < MIN_DATE:
                raise ValueError(EARLY)
            start = out.get("date") or _date(data.get("date"))
            if start is not None and e <= start:
                raise ValueError("End date must be after the start date.")
            if e > today:
                raise ValueError("Pick a date on or before today.")
        out["end_date"] = e
    if has("scope"):
        scope = data.get("scope") or "site"
        if scope not in ("site", "pages", "group"):
            raise ValueError("Pick a scope: all pages, pages or a section.")
        out["scope"] = scope
        out["pages"] = ""
        out["content_group"] = None
        if scope == "pages":
            out["pages"] = "\n".join(_clean_pages(site, data.get("pages")))
        elif scope == "group":
            gid = data.get("group")
            g = None
            if isinstance(gid, (int, str)) and not isinstance(gid, bool) and str(gid).strip().isdigit():
                g = ContentGroup.objects.filter(site=site, pk=int(gid)).first()
            if g is None:
                raise ValueError("Pick a section.")
            out["content_group"] = g
    return out
