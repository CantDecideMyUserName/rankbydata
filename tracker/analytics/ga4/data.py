from datetime import date

from tracker.models import (
    Ga4CountryDay, Ga4DeviceDay, Ga4EventDay, Ga4NotFoundDay, Ga4PageDay, Ga4SiteDay, Ga4SourceDay, SyncRun,
)
from tracker.sources import ga4 as ga4src

from .filters import g_and, split_sm

MAIN = ("sessions", "engaged", "key_events", "revenue", "users")
GA4_MAIN = ["sessions", "engagedSessions", "keyEvents", "totalRevenue", "activeUsers"]
GA4_EVENTS = ["eventCount", "activeUsers"]
GA4_NOTFOUND = ["sessions", "screenPageViews"]
TABLES = {
    "site_day": (Ga4SiteDay, (), MAIN),
    "page_day": (Ga4PageDay, ("page", "channel"), MAIN),
    "source_day": (Ga4SourceDay, ("source", "medium"), MAIN),
    "country_day": (Ga4CountryDay, ("country",), MAIN),
    "device_day": (Ga4DeviceDay, ("device",), MAIN),
    "event_day": (Ga4EventDay, ("event_name", "is_key_event"), ("event_count", "users")),
    "notfound_day": (Ga4NotFoundDay, ("page_path", "page_title", "source_medium"), ("sessions", "views")),
}
FIELDS = {
    "site_day": frozenset(),
    "page_day": frozenset({"page", "channel"}),
    "source_day": frozenset({"source", "medium", "sm"}),
    "country_day": frozenset({"country"}),
    "device_day": frozenset({"device"}),
    "event_day": frozenset({"event"}),
    "notfound_day": frozenset({"page", "sm", "source", "medium"}),
}
LIVE_DIMS = {
    "date": "date", "page": "landingPage", "channel": "sessionDefaultChannelGroup", "source": "sessionSource",
    "medium": "sessionMedium", "sm": "sessionSourceMedium", "country": "countryId", "device": "deviceCategory",
    "event": "eventName", "key": "isKeyEvent", "title": "pageTitle",
}
NOTFOUND_DIMS = {**LIVE_DIMS, "page": "pagePath"}
DATASET = {"site_day": "site", "page_day": "", "source_day": "", "country_day": "country", "device_day": "device",
           "event_day": "events", "notfound_day": "notfound"}
LIVE_CAP = "Live data capped at 100,000 rows."
NOT_SYNCED = "This report needs data that is not synced yet. Try again after the next sync."


class Unavailable(Exception):
    def __init__(self, code, message=None):
        super().__init__(message or code)
        self.code = code
        self.message = message


def add(store, key, vals):
    a = store.get(key)
    if a is None:
        store[key] = [*vals, 1]
        return
    for n, v in enumerate(vals):
        if v is not None and a[n] is not None:
            a[n] += v
        else:
            a[n] = None
    a[-1] += 1


def merge_into(store, key, agg):
    a = store.get(key)
    if a is None:
        store[key] = list(agg)
        return
    for n in range(len(agg) - 1):
        a[n] = None if a[n] is None or agg[n] is None else a[n] + agg[n]
    a[-1] += agg[-1]


def _fields(table, dv):
    if table == "page_day":
        return {"page": dv[0], "channel": dv[1]}
    if table == "source_day":
        return {"source": dv[0], "medium": dv[1], "sm": f"{dv[0]} / {dv[1]}"}
    if table == "country_day":
        return {"country": dv[0]}
    if table == "device_day":
        return {"device": dv[0]}
    if table == "event_day":
        return {"event": dv[0], "key": bool(dv[1])}
    if table == "notfound_day":
        s, m = split_sm(dv[2])
        return {"page": dv[0], "title": dv[1], "sm": dv[2], "source": s, "medium": m}
    return {}


def _ga4_date(v):
    return date(int(v[:4]), int(v[4:6]), int(v[6:8]))


def _norm(field, v):
    if field == "date":
        return _ga4_date(v)
    if field == "country":
        v = (v or "").upper()
        return v if len(v) == 2 and v.isalpha() else "ZZ"
    if field == "device":
        return (v or "").lower()
    if field == "key":
        return v == "true"
    return v


class Data:
    def __init__(self, ctx):
        self.ctx = ctx
        self.warnings = []
        self.went_live = False

    def periods(self):
        out = [self.ctx.range]
        if self.ctx.compare is not None:
            out.append(self.ctx.compare)
        return out

    def warn(self, msg):
        if msg not in self.warnings:
            self.warnings.append(msg)

    def need_connected(self):
        if not self.ctx.site.ga4_property:
            raise Unavailable("not_connected")

    def has_rows(self, table):
        key = f"has:{table}"
        if key not in self.ctx.memo:
            self.ctx.memo[key] = TABLES[table][0].objects.filter(site=self.ctx.site).exists()
        return self.ctx.memo[key]

    def synced(self, table):
        # empty tables can be synced
        return self.has_rows(table) or SyncRun.objects.filter(site=self.ctx.site, source="ga4", ok=True,
                                                              dataset=DATASET[table]).exists()

    def stored_ok(self, table):
        return self.ctx.filters.ok_on(FIELDS[table])

    def data_dates(self):
        if "dates" not in self.ctx.memo:
            ps = self.periods()
            lo, hi = min(p.start for p in ps), max(p.end for p in ps)
            model = Ga4SiteDay if self.has_rows("site_day") else Ga4SourceDay
            self.ctx.memo["dates"] = set(model.objects.filter(site=self.ctx.site, date__gte=lo, date__lte=hi)
                                         .values_list("date", flat=True).distinct())
        return self.ctx.memo["dates"]

    def scan(self, table, key_fn, periods=None):
        if not self.synced(table):
            raise Unavailable("not_synced", NOT_SYNCED)
        periods = periods or self.periods()
        model, dims, mets = TABLES[table]
        test = self.ctx.filters.tester(FIELDS[table])
        lo, hi = min(p.start for p in periods), max(p.end for p in periods)
        qs = model.objects.filter(site=self.ctx.site, date__gte=lo, date__lte=hi).values_list("date", *dims, *mets)
        # equal rows keep this order
        qs = qs.order_by("date", *dims)
        nd = len(dims)
        # only site_day users are exact
        drop = mets.index("users") if "users" in mets and table != "site_day" else None
        outs = [{} for _ in periods]
        for row in qs.iterator(chunk_size=20000):
            d = row[0]
            fields = _fields(table, row[1:1 + nd])
            if test is not None and not test(fields):
                continue
            k = key_fn(fields, d)
            if k is None:
                continue
            vals = row[1 + nd:]
            if drop is not None:
                vals = vals[:drop] + (None,) + vals[drop + 1:]
            for out, p in zip(outs, periods):
                if p.start <= d <= p.end:
                    add(out, k, vals)
        return outs

    def live_rows(self, key_fields, metrics, dimmap=LIVE_DIMS, extra=None, periods=None, mark=True):
        self.need_connected()
        periods = periods or self.periods()
        pushed, python = self.ctx.filters.split(dimmap)
        need = list(key_fields)
        tests = []
        for a in python:
            f = a.field_for(dimmap)
            if f is None:
                raise Unavailable("live_error", "This filter can't be used here.")
            tests.append((f, a.tests[f]))
            if f not in need:
                need.append(f)
        exprs = pushed + ([extra] if extra else [])
        try:
            payload = ga4src.live_report(self.ctx.site, [(p.start, p.end) for p in periods],
                                         [dimmap[f] for f in need], metrics, g_and(exprs) if exprs else None)
        except ga4src.LiveError as e:
            self.went_live = self.went_live or mark
            raise Unavailable("live_error", str(e)) from e
        self.went_live = self.went_live or mark
        if payload.get("count", 0) > len(payload.get("rows", [])):
            self.warn(LIVE_CAP)
        names = list(ga4src.RANGE_NAMES[:len(periods)])
        out = []
        for row in payload.get("rows", []):
            fields = {f: _norm(f, v) for f, v in zip(need, row["k"])}
            if "sm" in fields and "source" not in fields:
                fields["source"], fields["medium"] = split_sm(fields["sm"])
            if tests and not all(t(fields.get(f)) for f, t in tests):
                continue
            idx = names.index(row["r"]) if row["r"] in names else 0
            # GA4 repeats every date per range
            if "date" in fields and fields["date"] not in periods[idx]:
                continue
            out.append((idx, fields, row["m"]))
        return out

    def live(self, key_fields, metrics, key_fn, dimmap=LIVE_DIMS, extra=None, periods=None):
        periods = periods or self.periods()
        outs = [{} for _ in periods]
        for idx, fields, vals in self.live_rows(key_fields, metrics, dimmap, extra, periods):
            k = key_fn(fields, fields.get("date"))
            if k is not None:
                add(outs[idx], k, vals)
        return outs

    def keyed(self, table, key_fields, metrics, key_fn, dimmap=LIVE_DIMS, extra=None):
        self.need_connected()
        if self.stored_ok(table):
            return table, self.scan(table, key_fn)
        return "live", self.live(key_fields, metrics, key_fn, dimmap, extra)
