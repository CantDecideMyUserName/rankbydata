from datetime import timedelta

from django.db.models import Count, Exists, F, FloatField, OuterRef, Q

from tracker.analytics.data import Sum, Unavailable, add_into  # noqa: F401
from tracker.history import store as history
from tracker.models import BingPageWeek, BingQueryPageWeek, BingQueryWeek, BingSiteDay

TABLES = {
    "site_day": (BingSiteDay, "date", ()),
    "query_week": (BingQueryWeek, "week", ("query",)),
    "page_week": (BingPageWeek, "week", ("page",)),
    "query_page_week": (BingQueryPageWeek, "week", ("query", "page")),
}
# Bing week dated F covers F-7 to F-1
COVER = (7, 1)
TOP = 100
MAX_ROWS = 50000
TOP_WARNING = "Bing shows the top 100 queries and pages each week."
PAIRS_WARNING = "Queries by page cover your top 50 Bing pages."
ONE_DAY = timedelta(days=1)


def weekly(ctx):
    # whole Bing weeks, set in build_context
    return ctx.memo.get("weekly") or (ctx.range, ctx.compare, ctx.shift)


def covered(week):
    return week - timedelta(days=COVER[0]), week - timedelta(days=COVER[1])


def capped(site, ranges):
    for model in (BingQueryWeek, BingPageWeek):
        for r in ranges:
            if (model.objects.filter(site=site, week__gte=r.start, week__lte=r.end).order_by().values("week")
                    .annotate(n=Count("id")).filter(n__gte=TOP).exists()):
                return True
    return False


def choose(levels, need):
    q, p = "query" in levels, "page" in levels
    if need is None:
        return {(False, False): "site_day", (True, False): "query_week",
                (False, True): "page_week", (True, True): "query_page_week"}[(q, p)]
    if need == "query":
        return "query_page_week" if p else "query_week"
    if need == "page":
        return "query_page_week" if q else "page_week"
    raise ValueError(f"unknown need {need}")


class Data:
    def __init__(self, ctx):
        self.ctx = ctx
        self.warnings = []
        self.live = False

    def warn(self, text):
        if text not in self.warnings:
            self.warnings.append(text)

    def periods(self):
        wk, wcomp, _ = weekly(self.ctx)
        return [wk] if wcomp is None else [wk, wcomp]

    def span(self, col):
        wk, wcomp, _ = weekly(self.ctx)
        rs = sorted({r for r in (self.ctx.range, self.ctx.compare, wk, wcomp) if r is not None},
                    key=lambda r: r.start)
        merged = []
        for r in rs:
            if merged and r.start <= merged[-1][1] + ONE_DAY:
                merged[-1][1] = max(merged[-1][1], r.end)
            else:
                merged.append([r.start, r.end])
        q = Q()
        for a, b in merged:
            q |= Q(**{f"{col}__gte": a, f"{col}__lte": b})
        return q

    def weeks(self):
        key = "bing_weeks"
        if key not in self.ctx.memo:
            out = set()
            for model in (BingQueryWeek, BingPageWeek):
                out |= set(model.objects.filter(site=self.ctx.site).filter(self.span("week"))
                           .order_by().values_list("week", flat=True).distinct())
            self.ctx.memo[key] = out
        return self.ctx.memo[key]

    def days(self):
        key = "bing_days"
        if key not in self.ctx.memo:
            self.ctx.memo[key] = set(BingSiteDay.objects.filter(site=self.ctx.site).filter(self.span("date"))
                                     .values_list("date", flat=True))
        return self.ctx.memo[key]

    def _base(self, source):
        model, col, _ = TABLES[source]
        return model, col, model.objects.filter(site=self.ctx.site)

    def _pos(self, source, qs):
        f = self.ctx.filters
        if not f.positions:
            return qs
        if source == "query_week":
            return qs.filter(f.pos_q())
        if source == "query_page_week":
            # site level week position
            week = BingQueryWeek.objects.filter(site_id=OuterRef("site_id"), week=OuterRef("week"),
                                                query=OuterRef("query")).filter(f.pos_q())
            return qs.filter(Exists(week))
        return qs

    def _checks(self, source, group):
        f = self.ctx.filters
        _, _, fields = TABLES[source]
        idx = {name: k for k, name in enumerate(group)}
        preds = [(n, p) for n, p in (("query", f.query), ("page", f.page)) if n in fields and p is not None]
        for n, _ in preds:
            if n not in idx:
                idx[n] = len(group)
                group.append(n)
        return [(idx[n], p) for n, p in preds]

    def note(self, source):
        if source == "query_page_week" and self.pairs_missing():
            self.warn(PAIRS_WARNING)

    def pairs_missing(self):
        key = "pairs_missing"
        if key not in self.ctx.memo:
            site, pred = self.ctx.site, self.ctx.filters.page
            synced = set(BingQueryPageWeek.objects.filter(site=site).values_list("page", flat=True).distinct())
            pages = (BingPageWeek.objects.filter(site=site, impressions__gt=0).filter(self.span("week"))
                     .order_by().values_list("page", flat=True).distinct())
            self.ctx.memo[key] = any(p not in synced and (pred is None or pred(p)) for p in pages)
        return self.ctx.memo[key]

    def keyed(self, source, dims):
        model, col, base = self._base(source)
        group = list(dims)
        checks = self._checks(source, group)
        g = len(group)
        ann = {"c": Sum("clicks"), "i": Sum("impressions"),
               "pw": Sum(F("position") * F("impressions"), output_field=FloatField()),
               "pi": Sum("impressions", filter=Q(position__gt=0))}
        nk = len(dims)
        out = []
        for rng in self.periods():
            qs = self._pos(source, base.filter(**{f"{col}__gte": rng.start, f"{col}__lte": rng.end}).order_by())
            store = {}
            if group:
                it = qs.values_list(*group).annotate(**ann).iterator(chunk_size=20000)
            else:
                agg = qs.aggregate(**ann)
                it = [tuple(agg[k] for k in ann)]
            for r in it:
                if not all(pred(r[k]) for k, pred in checks):
                    continue
                c, i = r[g] or 0, r[g + 1] or 0
                if not c and not i:
                    continue
                key = r[0] if nk == 1 else (tuple(r[:nk]) if nk else None)
                add_into(store, key, c, i, r[g + 2] or 0.0, r[g + 3] or 0)
            # PostgreSQL groups in any order
            out.append(store if history.on() else dict(sorted(store.items())))
        return out[0], (out[1] if len(out) > 1 else None)

    def stream(self, source, dims=()):
        model, col, base = self._base(source)
        if source == "site_day":
            it = base.filter(self.span("date")).order_by().values_list("date", "clicks", "impressions")
            return ((d, None, c, i, 0.0, 0) for d, c, i in it.iterator(chunk_size=20000))
        group = list(dims)
        checks = self._checks(source, group)
        g = len(group)
        nk = len(dims)
        qs = self._pos(source, base.filter(self.span(col)).order_by())
        it = qs.values_list(col, *group).annotate(
            c=Sum("clicks"), i=Sum("impressions"),
            pw=Sum(F("position") * F("impressions"), output_field=FloatField()),
            pi=Sum("impressions", filter=Q(position__gt=0)),
        )

        def rows():
            for r in it.iterator(chunk_size=20000):
                if not all(pred(r[k + 1]) for k, pred in checks):
                    continue
                key = r[1] if nk == 1 else (tuple(r[1:nk + 1]) if nk else None)
                yield r[0], key, r[g + 1] or 0, r[g + 2] or 0, r[g + 3] or 0.0, r[g + 4] or 0

        return rows()

    def week_totals(self):
        key = "week_totals"
        if key not in self.ctx.memo:
            weeks = self.weeks()
            out = {}
            if not weeks:
                self.ctx.memo[key] = out
                return out
            a, b = covered(min(weeks))[0], covered(max(weeks))[1]
            days = dict((d, (c, i)) for d, c, i in BingSiteDay.objects.filter(
                site=self.ctx.site, date__gte=a, date__lte=b).values_list("date", "clicks", "impressions"))
            lo = min(days) if days else None
            for w in weeks:
                a, b = covered(w)
                if lo is None or b < lo:
                    continue
                c = i = 0
                d = a
                while d <= b:
                    v = days.get(d)
                    if v:
                        c += v[0]
                        i += v[1]
                    d += ONE_DAY
                out[w] = (c, i)
            self.ctx.memo[key] = out
        return self.ctx.memo[key]
