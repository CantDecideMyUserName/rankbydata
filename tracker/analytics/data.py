from contextlib import contextmanager
from contextvars import ContextVar
from datetime import date, timedelta
from operator import itemgetter

from django.db.models import Exists, F, FloatField, OuterRef, Q, Sum, Value

from aisearch.models import AiCountryDay, AiDeviceDay
from aisearch.sync import FIRST_DAY as AI_FIRST_DAY
from tracker.models import (
    GscCountryDay, GscDeviceDay, GscPageDay, GscQueryDay, GscQueryPageDay, GscSiteDay, GscTypePageDay,
    GscTypeSiteDay,
)

from .dates import short_date

MAX_ROWS = 50000
LIVE_CAP_WARNING = "Live data capped at 50,000 rows."
TABLES = {
    "site_day": (GscSiteDay, ()),
    "query_day": (GscQueryDay, ("query",)),
    "page_day": (GscPageDay, ("page",)),
    "query_page_day": (GscQueryPageDay, ("query", "page")),
    "country_day": (GscCountryDay, ("country",)),
    "device_day": (GscDeviceDay, ("device",)),
    "type_site_day": (GscTypeSiteDay, ()),
    "type_page_day": (GscTypePageDay, ("page",)),
    "ai_country_day": (AiCountryDay, ("country",)),
    "ai_device_day": (AiDeviceDay, ("device",)),
}
# position can be missing here
NULLABLE = ("type_", "ai_")
DIMS = ("query", "page", "country", "device")
ONE_DAY = timedelta(days=1)
# big enough for two ranges
MAX_STORES = 12
_stores = ContextVar("gsc_stores", default=None)
# synced separately from core
EXTRA = {"query_page_day": "Query and page", "country_day": "Country", "device_day": "Device"}


class Unavailable(Exception):
    def __init__(self, code, message=None):
        super().__init__(message or code)
        self.code = code
        self.message = message


# several reports on one site, read once
@contextmanager
def share_stores():
    token = _stores.set({})
    try:
        yield
    finally:
        _stores.reset(token)


def live_client():
    from tracker.sources import gsc_live

    return gsc_live


def _keyer(positions):
    if not positions:
        return lambda r: None
    return itemgetter(*positions)


def add_into(store, key, c, i, pw, pi):
    a = store.get(key)
    if a is None:
        store[key] = [c, i, pw, pi]
    else:
        a[0] += c
        a[1] += i
        a[2] += pw
        a[3] += pi


class Data:
    def __init__(self, ctx):
        self.ctx = ctx
        self.warnings = []
        self.live = False

    def periods(self):
        out = [self.ctx.range]
        if self.ctx.compare is not None:
            out.append(self.ctx.compare)
        return out

    def _core_bounds(self):
        key = "core_bounds"
        if key not in self.ctx.memo:
            qs = GscSiteDay.objects.filter(site=self.ctx.site, impressions__gt=0).order_by("date")
            first = qs.values_list("date", flat=True).first()
            last = qs.reverse().values_list("date", flat=True).first()
            self.ctx.memo[key] = (first, last)
        return self.ctx.memo[key]

    def _bounds(self, source):
        key = f"bounds:{source}"
        if key not in self.ctx.memo:
            qs = TABLES[source][0].objects.filter(site=self.ctx.site).order_by("date")
            first = qs.values_list("date", flat=True).first()
            last = qs.reverse().values_list("date", flat=True).first()
            self.ctx.memo[key] = (first, last)
        return self.ctx.memo[key]

    def _asked(self, rng):
        # Google has no earlier AI days
        return max(rng.start, AI_FIRST_DAY) if self.ctx.state.search_type == "ai" else rng.start

    def _live_ok(self):
        earliest = live_client().live_earliest()
        return all(self._asked(rng) >= earliest for rng in self.periods())

    def cover(self, source):
        if "+" in source:
            parts = [self.cover(x) for x in source.split("+")]
            return "live" if "live" in parts else "+".join(parts)
        if source not in EXTRA or self.ctx.state.search_type != "web":
            return source
        lo, hi = self._bounds(source)
        first, last = self._core_bounds()
        need = []
        if first is not None:
            for rng in self.periods():
                a, b = max(rng.start, first), min(rng.end, last)
                if a <= b:
                    need.append((a, b))
        if not need or (lo is not None and all(lo <= a and b <= hi for a, b in need)):
            return source
        if self._live_ok():
            return "live"
        if lo is None:
            raise Unavailable("not_synced")
        if lo > min(a for a, _ in need):
            self.warn(f"{EXTRA[source]} data starts on {short_date(lo)}.")
        if hi < max(b for _, b in need):
            self.warn(f"{EXTRA[source]} data ends on {short_date(hi)}.")
        return source

    def warn(self, text):
        if text not in self.warnings:
            self.warnings.append(text)

    def span_q(self):
        cur, cmp = self.ctx.range, self.ctx.compare
        if cmp is None:
            return Q(date__gte=cur.start, date__lte=cur.end)
        if cmp.end >= cur.start - ONE_DAY and cmp.start <= cur.end + ONE_DAY:
            return Q(date__gte=min(cur.start, cmp.start), date__lte=max(cur.end, cmp.end))
        return Q(date__gte=cur.start, date__lte=cur.end) | Q(date__gte=cmp.start, date__lte=cmp.end)

    def data_dates(self):
        key = "data_dates"
        if key not in self.ctx.memo:
            if self.ctx.state.search_type == "web":
                qs = GscSiteDay.objects.filter(site=self.ctx.site)
            else:
                qs = GscTypeSiteDay.objects.filter(site=self.ctx.site, search_type=self.ctx.state.search_type)
            self.ctx.memo[key] = set(qs.filter(self.span_q()).values_list("date", flat=True)) | self._quiet_days()
        return self.ctx.memo[key]

    def _quiet_days(self):
        # a day without AI answers is 0
        ctx, out = self.ctx, set()
        if ctx.state.search_type != "ai" or ctx.earliest is None:
            return out
        for rng in self.periods():
            d = max(rng.start, ctx.earliest)
            while d <= min(rng.end, ctx.through):
                out.add(d)
                d += ONE_DAY
        return out

    def _rows(self, source):
        qs = TABLES[source][0].objects.filter(site=self.ctx.site)
        if source.startswith("type_"):
            return qs.filter(search_type=self.ctx.state.search_type)
        if source.startswith("ai_"):
            return qs.annotate(position=Value(None, output_field=FloatField()))
        return qs

    def _qs(self, source):
        return self._rows(source).filter(self.span_q()).order_by()

    def _plan(self, source, dims):
        _, fields = TABLES[source]
        f = self.ctx.filters
        preds = [(n, p) for n, p in (("query", f.query), ("page", f.page), ("country", f.country),
                                     ("device", f.device)) if n in fields and p is not None]
        group = list(dims)
        for n, _ in preds:
            if n not in group:
                group.append(n)
        return preds, group

    def _pos_db(self, source, qs):
        f = self.ctx.filters
        if not (f.positions or f.position):
            return qs
        if source == "query_day":
            return qs.filter(f.pos_q())
        if source == "query_page_day":
            # site level (date, query) position
            day = GscQueryDay.objects.filter(site_id=OuterRef("site_id"), date=OuterRef("date"),
                                             query=OuterRef("query")).filter(f.pos_q())
            return qs.filter(Exists(day))
        return qs

    def _pos_pairs(self):
        key = "pos_pairs"
        if key not in self.ctx.memo:
            f = self.ctx.filters
            qs = (GscQueryDay.objects.filter(site=self.ctx.site).filter(self.span_q()).filter(f.pos_q())
                  .order_by().values_list("date", "query"))
            qp = f.query
            self.ctx.memo[key] = {(d.isoformat(), q) for d, q in qs.iterator(chunk_size=20000)
                                  if qp is None or qp(q)}
        return self.ctx.memo[key]

    def stream(self, source, dims=()):
        if source == "live":
            return self._live_stream(dims)
        return self._db_stream(source, dims)

    def keyed(self, source, dims):
        if source == "live":
            return self._live_keyed(dims)
        preds, group = self._plan(source, dims)
        return self._db_keyed(source, dims, preds, group)

    def _db_stream(self, source, dims):
        _, fields = TABLES[source]
        preds, group = self._plan(source, dims)
        qs = self._pos_db(source, self._qs(source))
        cols = ["date", *group]
        n = len(cols)
        raw = set(group) == set(fields)
        nullable = source.startswith(NULLABLE)
        if raw:
            it = qs.values_list(*cols, "clicks", "impressions", "position")
        else:
            ann = {"c": Sum("clicks"), "i": Sum("impressions"),
                   "pw": Sum(F("position") * F("impressions"), output_field=FloatField())}
            if nullable:
                ann["pi"] = Sum("impressions", filter=Q(position__isnull=False))
            it = qs.values_list(*cols).annotate(**ann)
        idx = {name: k + 1 for k, name in enumerate(group)}
        checks = [(idx[name], pred) for name, pred in preds]
        keyf = _keyer([idx[x] for x in dims])

        def rows():
            for r in it.iterator(chunk_size=20000):
                ok = True
                for k, pred in checks:
                    if not pred(r[k]):
                        ok = False
                        break
                if not ok:
                    continue
                if raw:
                    c, i, p = r[n], r[n + 1], r[n + 2]
                    if p is None:
                        yield r, c, i, 0.0, 0
                    else:
                        yield r, c, i, p * i, i
                else:
                    pw = r[n + 2] or 0.0
                    yield r, r[n], r[n + 1], pw, (r[n + 3] or 0) if nullable else r[n + 1]

        return ((r[0], keyf(r), c, i, pw, pi) for r, c, i, pw, pi in rows())

    def _db_keyed(self, source, dims, preds, group):
        nullable = source.startswith(NULLABLE)
        ann = {"c": Sum("clicks"), "i": Sum("impressions"),
               "pw": Sum(F("position") * F("impressions"), output_field=FloatField())}
        if nullable:
            ann["pi"] = Sum("impressions", filter=Q(position__isnull=False))
        g = len(group)
        idx = {name: k for k, name in enumerate(group)}
        checks = [(idx[name], pred) for name, pred in preds]
        keyf = _keyer([idx[x] for x in dims])
        f = self.ctx.filters
        held = _stores.get()
        if held is None:
            held = self.ctx.memo.setdefault("stores", {})
        plain = not preds and not (f.positions or f.position)
        out = []
        for rng in self.periods():
            # keeping f keeps its id
            key = (self.ctx.site.pk, source, tuple(dims), rng, self.ctx.state.search_type, None if plain else id(f))
            if key in held:
                out.append(held[key][1])
                continue
            qs = self._rows(source).filter(date__gte=rng.start, date__lte=rng.end)
            qs = self._pos_db(source, qs.order_by())
            if group:
                it = qs.values_list(*group).annotate(**ann).iterator(chunk_size=20000)
            else:
                agg = qs.aggregate(**ann)
                it = [tuple(agg[name] for name in ann)]
            store = {}
            for r in it:
                ok = True
                for k, pred in checks:
                    if not pred(r[k]):
                        ok = False
                        break
                if not ok:
                    continue
                c, i = r[g] or 0, r[g + 1] or 0
                if not c and not i:
                    continue
                add_into(store, keyf(r), c, i, r[g + 2] or 0.0, (r[g + 3] or 0) if nullable else i)
            while len(held) >= MAX_STORES:
                held.pop(next(iter(held)))
            held[key] = (f, store)
            out.append(store)
        return out[0], (out[1] if len(out) > 1 else None)

    def _live_call(self, rng, dims):
        client = live_client()
        earliest = client.live_earliest()
        start = self._asked(rng)
        if start > rng.end:
            return []
        if start < earliest:
            raise Unavailable("live_range")
        try:
            rows = client.live_query(self.ctx.site, start, rng.end, list(dims), filters=self.ctx.filters.gsc,
                                     search_type=self.ctx.state.search_type, row_limit=MAX_ROWS)
        except client.LiveRangeError:
            raise Unavailable("live_range") from None
        except client.LiveError as e:
            raise Unavailable("live_error", str(e) or None) from None
        self.live = True
        if len(rows) >= MAX_ROWS and LIVE_CAP_WARNING not in self.warnings:
            self.warnings.append(LIVE_CAP_WARNING)
        return rows

    def _check_live_range(self):
        earliest = live_client().live_earliest()
        if any(self._asked(rng) < earliest for rng in self.periods()):
            raise Unavailable("live_range")

    def _live_period(self, rng, dims, with_date):
        f = self.ctx.filters
        has_pos = bool(f.positions or f.position)
        need = list(dims)
        if with_date or has_pos:
            need.insert(0, "date")
        for d in DIMS:
            if d in f.live_dims and d not in need:
                need.append(d)
        if has_pos and "query" not in need:
            need.append("query")
        rows = self._live_call(rng, need)
        pos = {name: k for k, name in enumerate(need)}
        checks = [(pos[n], p) for n, p in (("query", f.query), ("page", f.page), ("country", f.country),
                                           ("device", f.device)) if n in pos and p is not None]
        kept = []
        for r in rows:
            keys = r["keys"]
            if all(pred(keys[k]) for k, pred in checks):
                kept.append(r)
        if has_pos:
            # same rule as stored
            good = self._pos_pairs()
            di, qi = pos["date"], pos["query"]
            kept = [r for r in kept if (r["keys"][di], r["keys"][qi][:300]) in good]
        di = pos["date"] if with_date else None
        keyf = _keyer([pos[x] for x in dims])
        for r in kept:
            keys = r["keys"]
            i = r["impressions"]
            p = r.get("position")
            d = date.fromisoformat(keys[di]) if di is not None else None
            yield d, keyf(keys), r["clicks"], i, (p * i if p is not None else 0.0), (i if p is not None else 0)

    def _live_keyed(self, dims):
        self._check_live_range()
        out = []
        for rng in self.periods():
            store = {}
            for _, key, c, i, pw, pi in self._live_period(rng, dims, False):
                add_into(store, key, c, i, pw, pi)
            out.append(store)
        return out[0], (out[1] if len(out) > 1 else None)

    def _live_stream(self, dims):
        self._check_live_range()
        cur_r = self.ctx.range
        rows = []
        for n, rng in enumerate(self.periods()):
            store = {}
            for d, key, c, i, pw, pi in self._live_period(rng, dims, True):
                if n and cur_r.start <= d <= cur_r.end:
                    continue
                add_into(store, (d, key), c, i, pw, pi)
            rows += [(d, key, *a) for (d, key), a in store.items()]
        return iter(rows)
