import math
from collections import defaultdict
from datetime import date, datetime, timedelta

from django.db.models import Exists, F, FloatField, OuterRef, Q
from django.db.models.functions import TruncMonth, TruncWeek

from tracker.analytics.data import Sum, passing
from tracker.analytics.dates import DateRange, add_months, make_buckets, short_date
from tracker.models import GscPageDay, GscQueryDay, GscQueryPageDay

from . import common as C

SORTS = ("label", "clicks", "d2", "yoy", "top10", "lost", "status")
HEAT_METRICS = ("clicks", "impressions")
HEAT_MONTHS = (3, 6, 12, 16)
HEAT_GRAINS = ("month", "week")
STATUSES = ("all", "critical", "warning")
VS = ("2mo", "yoy", "cell")
DAY = timedelta(days=1)
YEAR = timedelta(days=364)
CRITICAL_2MO = -50.0
CRITICAL_BOTH = -30.0
WARNING_2MO = -20.0
WARNING_YOY = -30.0
TOP_N = 10
HEAT_PCTL = 0.9
CHUNK = 400
ASC_FIRST = ("label", "d2", "yoy", "top10")
STATUS_RANK = {"critical": 2, "warning": 1}
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
MODELS = {"page_day": GscPageDay, "query_page_day": GscQueryPageDay}
MESSAGES = {
    "no_history": "This report needs at least 2 months of data.",
    "no_yoy": "There is no data from a year ago yet.",
    "country_device": "Country and device filters do not work on this report. Remove them to see it.",
}
PAGE_ONE = 10.5
# impressions needed to judge
DEMAND_MIN = 50
DEMAND_SEEN = 5
NOTE_PAGE = ("Clicks include anonymized queries. Top 10 queries and the query lists only count the queries "
             "Google shows, as in Search Console.")
NOTE_QUERY = ("With query filters, clicks only count the queries Google shows, so they are lower than the "
              "page totals in Search Console.")


def windows(through):
    last = DateRange(add_months(through, -2) + DAY, through)
    # same length as last
    before = DateRange(last.start - timedelta(days=last.days), last.start - DAY)
    yoy = DateRange(last.start - YEAR, through - YEAR)
    return last, before, yoy


def pct(cur, prev):
    if cur is None or not prev:
        return None
    return round((cur - prev) / prev * 100, 1)


def status_of(d2, yoy):
    if d2 is None or d2 >= 0:
        return None
    seasonal = yoy is not None and yoy >= 0
    both = yoy is not None and d2 <= CRITICAL_BOTH and yoy <= CRITICAL_BOTH
    if not seasonal and (d2 <= CRITICAL_2MO or both):
        return "critical"
    if d2 <= WARNING_2MO or (yoy is not None and yoy <= WARNING_YOY):
        return "warning"
    return None


def _iso(r):
    return {"start": r.start.isoformat(), "end": r.end.isoformat()}


def _span(r):
    return Q(date__gte=r.start, date__lte=r.end)


def _day(v):
    return v.date() if isinstance(v, datetime) else v


def _source(ctx):
    C.web_only(ctx)
    f = ctx.filters
    if "country" in f.levels or "device" in f.levels:
        raise C.Unavailable("country_device")
    if f.query is not None or f.positions or f.position:
        return "query_page_day"
    return "page_day"


def _bounds(ctx, src):
    key = f"decay_bounds:{src}"
    if key not in ctx.memo:
        qs = MODELS[src].objects.filter(site=ctx.site).order_by("date").values_list("date", flat=True)
        ctx.memo[key] = (qs.first(), qs.reverse().first())
    return ctx.memo[key]


def _history(ctx, src):
    lo, _ = _bounds(ctx, src)
    if lo is None:
        raise C.Unavailable("not_synced")
    if lo > add_months(ctx.through, -2) + DAY:
        raise C.Unavailable("no_history")
    return lo


# same rule as Data._pos_db
def _pos(ctx, qs):
    f = ctx.filters
    if not (f.positions or f.position):
        return qs
    day = GscQueryDay.objects.filter(site_id=OuterRef("site_id"), date=OuterRef("date"),
                                     query=OuterRef("query")).filter(f.pos_q())
    return qs.filter(Exists(day))


def _keep_page(ctx):
    pp = ctx.filters.page
    return (lambda p: True) if pp is None else pp


def _win_ann(last, before, yoy):
    pw, bpw = (Sum(F("position") * F("impressions"), filter=_span(r), output_field=FloatField())
               for r in (last, before))
    return {"lc": Sum("clicks", filter=_span(last)), "bc": Sum("clicks", filter=_span(before)),
            "yc": Sum("clicks", filter=_span(yoy)), "li": Sum("impressions", filter=_span(last)),
            "lpw": pw, "bi": Sum("impressions", filter=_span(before)), "bpw": bpw}


def _page_windows(ctx, src, wins):
    last, before, yoy = wins
    span = Q(date__gte=before.start, date__lte=last.end) | _span(yoy)
    keep_p = _keep_page(ctx)
    pages, queries = {}, None
    if src == "page_day":
        qs = (GscPageDay.objects.filter(site=ctx.site).filter(span).order_by().values_list("page")
              .annotate(**_win_ann(last, before, yoy)))
        for p, *vals in C.Data(ctx).fold((r for r in qs.iterator(chunk_size=20000) if keep_p(r[0])), 0, 1):
            pages[p] = [v or 0 for v in vals]
        return pages, queries
    queries = defaultdict(list)
    qs = passing(GscQueryPageDay.objects.filter(site=ctx.site).filter(span).order_by(), "query", ctx.filters.query)
    qs = _pos(ctx, qs).values_list("page", "query").annotate(**_win_ann(last, before, yoy))
    for p, q, *vals in C.Data(ctx).fold((r for r in qs.iterator(chunk_size=20000) if keep_p(r[0])), 0, 2):
        vals = [v or 0 for v in vals]
        a = pages.get(p)
        if a is None:
            pages[p] = list(vals)
        else:
            for k, v in enumerate(vals):
                a[k] += v
        lc, bc, _, li, lpw, bi, bpw = vals
        if li or bi:
            queries[p].append((q, bc, lc, bi, li, bpw, lpw))
    return pages, queries


def _page_query_lists(ctx, data, pages, wins):
    last, before, _ = wins
    try:
        C.stored(data, "query_page_day", before.start, last.end)
    except C.Unavailable:
        data.warn("Query data is not synced yet, so Top 10 queries is empty.")
        return {}
    out = defaultdict(list)
    ann = _win_ann(last, before, last)
    pages = sorted(data.stored_pages(pages))

    def rows():
        for n in range(0, len(pages), CHUNK):
            qs = (GscQueryPageDay.objects.filter(site=ctx.site, page__in=pages[n:n + CHUNK],
                                                 date__gte=before.start, date__lte=last.end)
                  .order_by().values_list("page", "query").annotate(**ann))
            # other queries count nowhere
            if not data.moves:
                qs = qs.filter(Q(bc__gt=0) | Q(bi__gte=DEMAND_SEEN))
            yield from qs.iterator(chunk_size=20000)

    for p, q, lc, bc, _, li, lpw, bi, bpw in data.fold(rows(), 0, 2):
        if bc or (bi or 0) >= DEMAND_SEEN:
            out[p].append((q, bc or 0, lc or 0, bi or 0, li or 0, bpw or 0, lpw or 0))
    return out


# searches now against before, same queries
def demand(items):
    then = now = 0
    for _, _, _, bi, li, bpw, lpw in items:
        if bi >= DEMAND_SEEN and li and bpw <= PAGE_ONE * bi and lpw <= PAGE_ONE * li:
            then, now = then + bi, now + li
    return now / then if then >= DEMAND_MIN else None


def recoverable(row, share):
    if not row["impressions"]:
        return row["lost"]
    if share is None:
        share = row["impressions"] / row["before_impressions"] if row["before_impressions"] else 1
    return max(0, round(row["before"] * min(1, share) - row["clicks"]))


def top_queries(items, n=TOP_N):
    top = sorted((x for x in items if x[1] > 0), key=lambda x: (-x[1], -x[3], x[0]))[:n]
    return [{"query": q, "before": bc, "clicks": lc, "change": pct(lc, bc)} for q, bc, lc, *_ in top]


def _rows(ctx, data, mc):
    key = f"decay_rows:{mc}"
    if key in ctx.memo:
        return ctx.memo[key]
    src = _source(ctx)
    wins = windows(ctx.through)
    last, before, yoy = wins
    lo = _history(ctx, src)
    C.stored(data, src, before.start, last.end)
    has_yoy = lo <= yoy.start
    pages, queries = _page_windows(ctx, src, wins)
    rows = []
    for p, (lc, bc, yc, li, lpw, bi, _) in pages.items():
        if bc < mc or lc >= bc:
            continue
        d2 = pct(lc, bc)
        y = pct(lc, yc) if has_yoy else None
        st = status_of(d2, y)
        if st is None:
            continue
        row = C.page_info(ctx, p)
        row.update({"clicks": lc, "before": bc, "yoy_clicks": yc if has_yoy else None, "lost": bc - lc,
                    "d2": d2, "yoy": y, "top10": None, "status": st, "impressions": li,
                    "position": round(lpw / li, 1) if li else None, "before_impressions": bi,
                    "top_queries": []})
        rows.append(row)
    if queries is None:
        queries = _page_query_lists(ctx, data, [r["key"] for r in rows], wins) if rows else {}
    for r in rows:
        top = top_queries(queries.get(r["key"], ()))
        r["top_queries"] = top
        share = demand(queries.get(r["key"], ()))
        r["searches"] = None if share is None else round((share - 1) * 100, 1)
        r["recoverable"] = recoverable(r, share)
        if top:
            r["top10"] = pct(sum(x["clicks"] for x in top), sum(x["before"] for x in top))
    out = (src, wins, has_yoy, rows)
    ctx.memo[key] = out
    return out


def _sort_key(sort):
    def key(r):
        if sort == "label":
            return r["label"].lower()
        if sort == "status":
            return STATUS_RANK[r["status"]]
        return r[sort]

    return key


def _sort_rows(rows, sort, desc):
    sort = sort if sort in SORTS else "lost"
    if desc is None:
        desc = sort not in ASC_FIRST
    keyf = _sort_key(sort)
    rows = sorted(rows, key=lambda r: (-r["lost"], r["label"]))
    have = [r for r in rows if keyf(r) is not None]
    none = [r for r in rows if keyf(r) is None]
    have.sort(key=keyf, reverse=desc)
    return have + none, sort, ("desc" if desc else "asc")


def _search(rows, search):
    s = (search or "").strip().lower()
    return [r for r in rows if s in r["label"].lower() or s in r["key"].lower()] if s else rows


def _notice(src):
    return NOTE_PAGE if src == "page_day" else NOTE_QUERY


def _table(ctx, data, mc, status, sort, desc, search):
    src, wins, has_yoy, rows = _rows(ctx, data, mc)
    rows = _search(rows, search)
    counts = {"all": len(rows), "critical": 0, "warning": 0}
    for r in rows:
        counts[r["status"]] += 1
    lost = sum(max(r["lost"], 0) for r in rows)
    if status in ("critical", "warning"):
        rows = [r for r in rows if r["status"] == status]
    rows, sort, d = _sort_rows(rows, sort, desc)
    last, before, yoy = wins
    payload = {"windows": {"last": _iso(last), "before": _iso(before), "yoy": _iso(yoy)}, "has_yoy": has_yoy,
               "params": {"mc": mc, "status": status}, "counts": counts, "lost_clicks": lost, "sort": sort, "dir": d,
               "notice": _notice(src)}
    return src, payload, rows


def _drop_range_warnings(ctx, out):
    noise = [w for w in ctx.warnings if w not in ctx.state.warnings and w not in ctx.filters.warnings]
    out["warnings"] = [w for w in out["warnings"] if w not in noise]
    return out


def _run(ctx, fn):
    return _drop_range_warnings(ctx, C.run(ctx, "decay", fn, MESSAGES))


def decaying_pages(ctx, mc=10, status="all", sort=None, desc=None, search="", page=1, per=50):
    def fn(data):
        src, payload, rows = _table(ctx, data, mc, status, sort, desc, search)
        payload["rows"], payload["pagination"] = C.paginate(rows, page, per)
        return src, payload

    return _run(ctx, fn)


def _bkey(d, grain):
    d = _day(d)
    if grain == "month":
        return (d.year, d.month)
    return d - timedelta(days=d.weekday())


def heat_buckets(through, months, grain, first=None):
    if grain == "month":
        start = add_months(date(through.year, through.month, 1), -(months - 1))
    else:
        s = add_months(through, -months) + DAY
        start = s - timedelta(days=s.weekday())
    if first is not None and first > start:
        start = first
    return make_buckets(DateRange(start, through), grain)


def bucket_label(b, grain, long=False):
    m = MONTHS[b.start.month - 1]
    if grain == "month":
        text = f"{m} {b.start.year}" if long else f"{m} {b.start.year % 100:02d}"
    else:
        text = f"Week of {short_date(b.start)}" if long else f"{b.start.day} {m}"
    return f"{text} (partial)" if long and b.partial else text


def _heat_cells(ctx, src, buckets, grain):
    n = len(buckets)
    index = {_bkey(b.start, grain): k for k, b in enumerate(buckets)}
    trunc = TruncMonth("date") if grain == "month" else TruncWeek("date")
    start, end = buckets[0].start, buckets[-1].end
    keep_p, name = _keep_page(ctx), C.Data(ctx).page_name(("page",))
    cells = {}

    def add(p, b, c, i):
        k = index.get(_bkey(b, grain))
        if k is None:
            return
        if name is not None:
            p = name(p)
        a = cells.get(p)
        if a is None:
            a = cells[p] = ([0] * n, [0] * n)
        a[0][k] += c or 0
        a[1][k] += i or 0

    if src == "page_day":
        qs = (GscPageDay.objects.filter(site=ctx.site, date__gte=start, date__lte=end).order_by()
              .annotate(b=trunc).values_list("b", "page").annotate(c=Sum("clicks"), i=Sum("impressions")))
        for b, p, c, i in qs.iterator(chunk_size=20000):
            if keep_p(p):
                add(p, b, c, i)
        return cells
    qs = GscQueryPageDay.objects.filter(site=ctx.site, date__gte=start, date__lte=end).order_by()
    qs = _pos(ctx, passing(qs, "query", ctx.filters.query))
    qs = qs.annotate(b=trunc).values_list("b", "page").annotate(c=Sum("clicks"), i=Sum("impressions"))
    for b, p, c, i in qs.iterator(chunk_size=20000):
        if keep_p(p):
            add(p, b, c, i)
    return cells


def auto_threshold(values):
    vals = sorted(v for v in values if v > 0)
    if not vals:
        return 0
    return vals[max(0, math.ceil(HEAT_PCTL * len(vals)) - 1)]


def _heat(ctx, data, metric, months, grain, threshold, search, mc):
    src = _source(ctx)
    lo = _history(ctx, src)
    buckets = heat_buckets(ctx.through, months, grain)
    if lo > buckets[0].start:
        data.warn(f"Data starts on {short_date(lo)}.")
        buckets = heat_buckets(ctx.through, months, grain, lo)
    C.stored(data, src, buckets[0].start, ctx.through)
    m = HEAT_METRICS.index(metric)
    cells = _heat_cells(ctx, src, buckets, grain)
    _, _, _, decaying = _rows(ctx, data, mc)
    flagged = {r["key"]: r["status"] for r in decaying}
    rows = []
    for p, pair in cells.items():
        values = pair[m]
        total = sum(values)
        if not total:
            continue
        row = C.page_info(ctx, p)
        row.update({"values": values, "total": total, "decaying": p in flagged, "status": flagged.get(p)})
        rows.append(row)
    auto = auto_threshold(v for r in rows for v in r["values"])
    ht = threshold if threshold else auto
    if isinstance(ht, float) and ht.is_integer():
        ht = int(ht)
    mx = max((v for r in rows for v in r["values"]), default=0)
    rows.sort(key=lambda r: (-r["total"], r["label"]))
    rows = _search(rows, search)
    bks = [{"start": b.start.isoformat(), "end": b.end.isoformat(), "label": bucket_label(b, grain),
            "title": bucket_label(b, grain, True), "partial": b.partial} for b in buckets]
    payload = {"params": {"hm": metric, "hn": months, "hg": grain, "ht": ht, "ht_auto": not threshold,
                          "auto_ht": auto, "mc": mc},
               "buckets": bks, "max": mx, "notice": _notice(src)}
    return src, payload, rows, buckets


def heatmap(ctx, metric="clicks", months=16, grain="month", threshold=None, search="", page=1, per=50, mc=10):
    def fn(data):
        src, payload, rows, _ = _heat(ctx, data, metric, months, grain, threshold, search, mc)
        payload["rows"], payload["pagination"] = C.paginate(rows, page, per)
        return src, payload

    return _run(ctx, fn)


def _query_windows(ctx, vs, cell):
    last, before, yoy = windows(ctx.through)
    if vs == "cell" and cell:
        prev = DateRange(*cell)
        cur = DateRange(ctx.through - timedelta(days=prev.days - 1), ctx.through)
        if prev.end < cur.start:
            return "cell", cur, prev
    if vs == "yoy":
        return "yoy", last, yoy
    return "2mo", last, before


def page_queries(ctx, url, vs="2mo", limit=50, cell=None):
    def fn(data):
        _source(ctx)
        vs_used, cur, prev = _query_windows(ctx, vs, cell)
        src = "query_page_day"
        lo, _ = _bounds(ctx, src)
        if lo is None:
            raise C.Unavailable("not_synced")
        if vs_used == "yoy" and lo > prev.start:
            raise C.Unavailable("no_yoy")
        C.stored(data, src, prev.start, cur.end)
        pw = F("position") * F("impressions")
        ann = {"cc": Sum("clicks", filter=_span(cur)), "ci": Sum("impressions", filter=_span(cur)),
               "cp": Sum(pw, filter=_span(cur), output_field=FloatField()),
               "pc": Sum("clicks", filter=_span(prev)), "pi": Sum("impressions", filter=_span(prev)),
               "pp": Sum(pw, filter=_span(prev), output_field=FloatField())}
        qs = GscQueryPageDay.objects.filter(site=ctx.site, page__in=data.stored_pages([url]))
        qs = qs.filter(_span(cur) | _span(prev)).order_by()
        qs = _pos(ctx, passing(qs, "query", ctx.filters.query))
        found = []
        tc, tp = [0, 0, 0.0, 0], [0, 0, 0.0, 0]
        for q, cc, ci, cp, pc, pi, pp in qs.order_by().values_list("query").annotate(**ann).iterator():
            a, b = [cc or 0, ci or 0, cp or 0.0, ci or 0], [pc or 0, pi or 0, pp or 0.0, pi or 0]
            if not (a[0] or a[1] or b[0] or b[1]):
                continue
            for k in range(4):
                tc[k] += a[k]
                tp[k] += b[k]
            found.append((q, a, b))
        found.sort(key=lambda x: (x[1][0] - x[2][0], -x[2][0], -x[1][1], x[0]))
        rows = []
        for q, a, b in found[:limit]:
            row = C.query_info(ctx, q)
            row["cur"], row["prev"] = C.metrics_of(a), C.metrics_of(b)
            row["change"] = C.change(a[0], b[0], "clicks")
            rows.append(row)
        info = C.page_info(ctx, url)
        totals = {"cur": C.metrics_of(tc), "prev": C.metrics_of(tp), "change": C.change(tc[0], tp[0], "clicks")}
        return src, {"page": info, "vs": vs_used, "windows": {"cur": _iso(cur), "prev": _iso(prev)},
                     "totals": totals, "total": len(found), "more": max(0, len(found) - limit), "rows": rows}

    return _run(ctx, fn)


TABLE_HEADER = ["Page", "Status", "Clicks last 2 months", "Clicks 2 months before", "Clicks last 2 months change %",
                "Clicks YoY change %", "Top 10 queries change %", "Clicks lost"]


def export_rows(ctx, part="table", **kwargs):
    kwargs = {k: v for k, v in kwargs.items() if k not in ("page", "per")}
    held = {}
    if part == "heatmap":
        def fn(data):
            src, payload, rows, buckets = _heat(ctx, data, kwargs.get("metric", "clicks"), kwargs.get("months", 16),
                                                kwargs.get("grain", "month"), kwargs.get("threshold"),
                                                kwargs.get("search", ""), kwargs.get("mc", 10))
            held["rows"], held["buckets"] = rows, buckets
            return src, {}

        _run(ctx, fn)
        grain = kwargs.get("grain", "month")
        header = ["Page", *(bucket_label(b, grain, True) for b in held.get("buckets", ())), "Total"]
        return header, [[r["url"], *r["values"], r["total"]] for r in held.get("rows", ())]

    def fn(data):
        src, _, rows = _table(ctx, data, kwargs.get("mc", 10), kwargs.get("status", "all"), kwargs.get("sort"),
                              kwargs.get("desc"), kwargs.get("search", ""))
        held["rows"] = rows
        return src, {}

    _run(ctx, fn)
    rows = [[r["url"], r["status"].title(), r["clicks"], r["before"], r["d2"], r["yoy"], r["top10"], r["lost"]]
            for r in held.get("rows", ())]
    return TABLE_HEADER, rows
