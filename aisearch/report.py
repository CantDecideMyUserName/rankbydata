from collections import defaultdict
from dataclasses import replace
from datetime import timedelta

from django.db.models import Max, Sum

from moved.join import moves_of
from tracker.analytics.context import build_context
from tracker.analytics.countries import country_info, device_label
from tracker.analytics.data import Data, Unavailable
from tracker.analytics.dates import DateRange, data_bounds, short_date
from tracker.analytics.filters import priority_page_predicate, url_path
from tracker.analytics.sections import MESSAGES as SHARED, change
from tracker.analytics.sources import UNAVAILABLE, choose_source
from tracker.models import GscSiteDay, GscTypePageDay, GscTypeSiteDay, SyncRun

from .models import AiCountryDay, AiDeviceDay
from .sync import DISCOVER, FIRST_DAY, TYPE

TABLES = {
    "": (GscTypeSiteDay, {"search_type": TYPE}),
    "page": (GscTypePageDay, {"search_type": TYPE}),
    "country": (AiCountryDay, {}),
    "device": (AiDeviceDay, {}),
}
# AI numbers may end earlier
LAG = timedelta(days=5)
MAX_ROWS = 500
# clicks under average worth a look
MIN_MISSED = 2
SINCE = f"Google shares these numbers from {short_date(FIRST_DAY)}"
MESSAGES = {
    "not_connected": "Google is not connected for this site.",
    "not_synced": "These numbers come with the next sync.",
    "too_early": f"{SINCE}. Pick later dates.",
    "no_queries": "Google does not share queries for AI answers, so query filters do not work here.",
    "live_range": "Filters on two things at once cover the last 16 months only.",
    "live_error": SHARED["live_error"],
}


class Report:
    def __init__(self, site, state, user=None):
        self.site, self.live = site, False
        self.first, through = data_bounds(site)
        self.gone = self._gone()
        self.last = GscTypeSiteDay.objects.filter(site=site, search_type=TYPE, impressions__gt=0).aggregate(
            d=Max("date"))["d"]
        if self.last and timedelta(0) < through - self.last <= LAG:
            through = self.last
        self.through = through
        # days before hold no AI numbers
        self.earliest = max(FIRST_DAY, self.first or FIRST_DAY)

        def context(kind, st):
            return build_context(site, replace(st, search_type=kind, warnings=()), user,
                                 bounds=lambda *a: (self.earliest, through))

        web = context("web", state)
        self.asked = web.compare
        self.cut = web.range.start < self.earliest
        if web.range.end < self.earliest:
            self.gone = self.gone or "too_early"
        elif self.cut:
            state = replace(state, range_id="custom", start=self.earliest, end=web.range.end)
            web = context("web", state)
        self.comparable = None
        if self.asked:
            self.comparable = not self.cut and self.asked.start >= self.earliest
        if not self.comparable:
            state = replace(state, compare="off")
            web = context("web", state)
        self.web, self.ai = web, context(TYPE, state)
        self.of = lambda kind: context(kind, state)
        self.levels = web.filters.levels
        if "query" in self.levels:
            self.gone = self.gone or "no_queries"

    def _gone(self):
        if not self.site.gsc_property and not self.first:
            return "not_connected"
        if not self.first or not (
                SyncRun.objects.filter(site=self.site, source="gsc", dataset=TYPE, ok=True).exists()
                or GscTypeSiteDay.objects.filter(site=self.site, search_type=TYPE).exists()):
            return "not_synced"
        return None

    def periods(self):
        return [self.web.range] + ([self.web.compare] if self.web.compare else [])

    def notice(self):
        since = SINCE if self.earliest == FIRST_DAY else f"Data for this site starts on {short_date(self.earliest)}"
        if self.asked and not self.comparable:
            return f"No earlier data to compare. {since}."
        return f"{since}." if self.cut else None

    # clicks and times shown, by day or by dim
    def _stored(self, dim, by_day):
        field = next(iter(self.levels | ({dim} if dim else set())), "")
        model, only = TABLES[field]
        test = getattr(self.ai.filters, field) if field else None
        cols = (["date"] if by_day else []) + ([field] if field else [])
        out, name = [], None
        if dim == "page" and not by_day:
            name = Data(self.ai).page_name(("page",))
        for rng in self.periods():
            rows = (model.objects.filter(site=self.site, date__range=(rng.start, rng.end), **only).order_by()
                    .values_list(*cols).annotate(c=Sum("clicks"), i=Sum("impressions")))
            store = defaultdict(lambda: [0, 0])
            for r in rows:
                if test is None or test(r[-3]):
                    a = store[name(r[0]) if name else r[0]]
                    a[0] += r[-2]
                    a[1] += r[-1]
            out.append(store)
        return out

    def _live(self, ctx, dim, by_day):
        data = Data(ctx)
        self.live = True
        if not by_day:
            cur, prev = data.keyed("live", (dim,))
            return [cur] if prev is None else [cur, prev]
        return self._split(data.stream("live"))

    def _split(self, rows):
        days = defaultdict(lambda: [0, 0])
        for d, _, c, i, *_ in rows:
            days[d][0] += c
            days[d][1] += i
        return [{d: a for d, a in days.items() if d in rng} for rng in self.periods()]

    def answers(self, dim="", by_day=False):
        if len(self.levels | ({dim} if dim else set())) > 1:
            return self._live(self.ai, dim, by_day)
        return self._stored(dim, by_day)

    # AI clicks are already in these
    def google(self, dim="", by_day=False):
        data = Data(self.web)
        src = data.cover(choose_source(self.web, dim or None))
        if src == "live":
            return self._live(self.web, dim, by_day)
        if by_day:
            return self._split(data.stream(src))
        cur, prev = data.keyed(src, (dim,))
        return [cur] if prev is None else [cur, prev]

    # clicks and times shown per period
    def _sums(self, kind):
        ctx = self.of(kind)
        src = choose_source(ctx)
        if src == UNAVAILABLE:
            return None
        days = self._live(ctx, "", True) if src == "live" else self._split(Data(ctx).stream(src))
        return [[sum(v[n] for v in d.values()) for n in (0, 1)] for d in days]

    # part of Discover, never of these
    def discover(self):
        if not GscTypeSiteDay.objects.filter(site=self.site, search_type=DISCOVER, impressions__gt=0).exists():
            return None
        mine = self._sums(DISCOVER)
        if mine is None:
            return None
        every = self._sums("discover") or [None] * len(mine)
        out = []
        for (clicks, shown), whole in zip(mine, every):
            out.append({"clicks": clicks, "impressions": shown, "ctr": round(clicks / shown, 4) if shown else None,
                        "discover_clicks": whole and whole[0],
                        "share": round(clicks / whole[0], 4) if whole and whole[0] else None})
        return {"cur": out[0], "prev": out[1] if len(out) > 1 else None}


def _numbers(ai, google):
    clicks, shown = (ai or (0, 0))[:2]
    return {"clicks": clicks, "impressions": shown, "ctr": round(clicks / shown, 4) if shown else None,
            "position": None, "google_clicks": google, "share": round(clicks / google, 4) if google else None}


def _iso(d):
    return d.isoformat() if d else None


def _span(r):
    return {"start": _iso(r.start), "end": _iso(r.end)} if r else {"start": None, "end": None}


def _run(name, site, state, user, fn):
    rep = Report(site, state, user)
    rng, asked = rep.web.range, rep.asked
    out = {"section": name, "live": False,
           "range": {**_span(rng), "days": rng.days, "granularity": rep.web.granularity},
           "granularities": rep.web.granularities, "through": _iso(rep.through) if rep.first else None,
           "earliest": _iso(rep.earliest), "last": _iso(rep.last),
           "compare": {"mode": state.compare, **_span(asked), "days": asked.days} if asked else None,
           "comparable": rep.comparable, "notice": rep.notice(), "unavailable": None,
           "warnings": [*state.warnings, *rep.web.filters.warnings]}
    try:
        if rep.gone:
            raise Unavailable(rep.gone)
        out.update(fn(rep))
    except Unavailable as e:
        text = e.message or MESSAGES.get(e.code) or SHARED.get(e.code, e.code)
        out["unavailable"] = {"code": e.code, "message": text}
    out["live"] = rep.live
    return out


def overview(site, state, user=None):
    def fn(rep):
        ai, google = rep.answers(by_day=True), rep.google(by_day=True)

        def total(n, rng):
            a, g = [0, 0], 0
            for d, v in ai[n].items():
                if d in rng:
                    a = [a[0] + v[0], a[1] + v[1]]
            for d, v in google[n].items():
                g += v[0] if d in rng else 0
            return _numbers(a, g)

        def series(n, buckets):
            rows = [total(n, DateRange(b.start, b.end)) if b else {} for b in buckets]
            return {k: [r.get(k) for r in rows] for k in ("clicks", "impressions", "ctr", "google_clicks", "share")}

        two = len(ai) > 1
        cur, prev = total(0, rep.web.range), total(1, rep.web.compare) if two else None
        return {
            "totals": {"cur": cur, "prev": prev,
                       "change": {k: change(cur[k], prev[k], "ctr" if k == "share" else k)
                                  for k in ("clicks", "impressions", "ctr", "share")} if two else None},
            "discover": rep.discover(),
            "buckets": [{**_span(b), "partial": b.partial} for b in rep.web.buckets],
            "prev_buckets": [_span(b) for b in rep.web.prev_buckets] if two else None,
            "series": {"cur": series(0, rep.web.buckets), "prev": series(1, rep.web.prev_buckets) if two else None},
        }

    return _run("google-ai", site, state, user, fn)


def _rows(rep, dim, make):
    ai, google = rep.answers(dim), rep.google(dim)
    before = ai[1] if len(ai) > 1 else {}
    out = []
    for key in {**ai[0], **before}:
        if not (ai[0].get(key) or [0, 0])[1] and not (before.get(key) or [0, 0])[1]:
            continue
        cur = _numbers(ai[0].get(key), (google[0].get(key) or [0])[0])
        prev = _numbers(before.get(key), (google[1].get(key) or [0])[0]) if len(ai) > 1 else None
        out.append({"key": key, **make(key), "cur": cur, "prev": prev,
                    "change": change(cur["clicks"], prev["clicks"]) if prev else None})
    out.sort(key=lambda r: (-r["cur"]["clicks"], -r["cur"]["impressions"], r["key"]))
    return out


def pages(site, state, user=None):
    def fn(rep):
        starred = priority_page_predicate(site, rep.web.range, moves=moves_of(site))
        rows = _rows(rep, "page", lambda p: {"label": url_path(p), "url": p, "filter": f"page:equals:{p}",
                                             "priority": starred(p)})
        clicks, shown = (sum(r["cur"][k] for r in rows) for k in ("clicks", "impressions"))
        average = clicks / shown if shown else 0
        for r in rows:
            missed = r["cur"]["impressions"] * average - r["cur"]["clicks"]
            # under half the usual CTR
            low = r["cur"]["clicks"] < r["cur"]["impressions"] * average / 2
            r["missed"] = round(missed) if low and missed >= MIN_MISSED else 0
        kept = rows
        if len(rows) > MAX_ROWS:
            # room for every view
            orders = (lambda r: -r["missed"], lambda r: -abs((r["change"] or {}).get("abs") or 0))
            keep = {r["key"] for order in orders for r in sorted(rows, key=order)[:MAX_ROWS // 4]}
            most = sorted(rows, key=lambda r: (-r["cur"]["clicks"], -r["cur"]["impressions"]))
            keep |= {r["key"] for r in [r for r in most if r["key"] not in keep][:MAX_ROWS - len(keep)]}
            kept = [r for r in rows if r["key"] in keep]
        return {"rows": kept, "total_rows": len(rows), "average_ctr": round(average, 4) if shown else None}

    return _run("google-ai-pages", site, state, user, fn)


def places(site, state, user=None):
    def country(code):
        iso2, name = country_info(code)
        return {"label": name, "code": code, "iso2": iso2, "filter": f"country:include:{code}"}

    def device(code):
        return {"label": device_label(code), "code": code, "filter": f"device:include:{code}"}

    def fn(rep):
        found = _rows(rep, "country", country)
        return {"countries": {"rows": found[:20], "total_rows": len(found)},
                "devices": {"rows": _rows(rep, "device", device)}}

    return _run("google-ai-places", site, state, user, fn)


PARTS = {"": overview, "pages/": pages, "places/": places}
