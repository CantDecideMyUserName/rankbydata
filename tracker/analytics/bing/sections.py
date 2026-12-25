import math
import re
from collections import defaultdict
from dataclasses import replace
from urllib.parse import quote_plus

from django.db.models import Count, Q

from tracker.analytics.context import comparable
from tracker.analytics.dates import (
    PRESETS, compare_buckets, comparison_range, preset_label, preset_range, resolve_range,
)
from tracker.analytics.errors import StateError
from tracker.analytics.filters import brand_key, brand_predicate, memo, url_path
from tracker.analytics.rx import SlowRegex
from tracker.analytics.sections import Spec, change, merge, metrics_of, rank, rank_tracked, val
from tracker.models import (
    BingPageWeek, BingQueryPageWeek, BingQueryWeek, BingSiteDay, ContentGroup, Keyword, SavedFilter, TopicCluster,
)

from .context import resolve_granularity, week_buckets
from .data import MAX_ROWS, TOP, Data, Unavailable, add_into, choose, covered, weekly
from .filters import cached_pred, compiled_rules, priority_pages
from .state import DEFAULT_METRIC, METRICS, state_to_query

EXPAND_SECTIONS = ("clusters", "groups", "queries", "pages", "new_queries", "new_pages", "tracked")
EXPORT_SECTIONS = EXPAND_SECTIONS + ("chart", "branded", "counting")
TABS = ("all", "growing", "decaying")
SORTS = ("label", "clicks", "impressions", "ctr", "position", "change")
COLUMNS = ["label", "clicks", "impressions", "ctr", "position", "change"]
COUNT_BUCKETS = ("total", "1-3", "4-10", "11-20", "21+")
BRAND_KEYS = ("branded", "non_branded", "other")
NO_COMPARISON = "This report is only available when a comparison period is selected."
DAY_POSITION = "Bing gives position by week. Pick Week to see it on the chart."
MESSAGES = {
    "no_brand": "Define your brand's keywords to enable this report",
    "no_clusters": "Group queries by topic and track clicks, impressions and rankings for each cluster.",
    "slow_brand": "Your brand pattern is too slow. Make it simpler in settings.",
    "not_synced": "Bing pages are not synced yet. Try again after the next sync.",
    "not_connected": "Connect Bing Webmaster Tools under Account, Connections.",
    "no_comparison": NO_COMPARISON,
}
_HOST = re.compile(r"^https?://[^/]+")


def _iso(d):
    return d.isoformat() if d else None


def _range_info(ctx):
    r = ctx.range
    return {"start": _iso(r.start), "end": _iso(r.end), "days": r.days, "granularity": ctx.granularity}


def _compare_info(ctx):
    c = ctx.compare
    if c is None:
        return None
    return {"mode": ctx.state.compare, "start": _iso(c.start), "end": _iso(c.end), "days": c.days}


def _metric(metric, allowed=METRICS):
    return metric if metric in allowed else DEFAULT_METRIC


def _clamp(value, lo, hi, default):
    try:
        value = int(value)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, value))


def _bucket_json(buckets, partial=True):
    if partial:
        return [{"start": _iso(b.start), "end": _iso(b.end), "partial": b.partial} for b in buckets]
    return [{"start": _iso(b.start), "end": _iso(b.end)} if b else {"start": None, "end": None} for b in buckets]


def _connected(ctx):
    key = "connected"
    if key not in ctx.memo:
        site = ctx.site
        ctx.memo[key] = bool(site.bing_site_url) or BingSiteDay.objects.filter(site=site).exists() or \
            BingQueryWeek.objects.filter(site=site).exists()
    return ctx.memo[key]


def _run(ctx, section, fn):
    out = {"section": section, "live": False, "source": None, "range": _range_info(ctx),
           "compare": _compare_info(ctx), "notice": None, "unavailable": None, "warnings": list(ctx.warnings),
           "comparable": comparable(ctx.compare, ctx.range, ctx.earliest)}
    data = Data(ctx)
    try:
        if not _connected(ctx):
            raise Unavailable("not_connected")
        source, payload = fn(data)
        out["source"] = source
        out.update(payload)
    except Unavailable as u:
        out["unavailable"] = {"code": u.code, "message": u.message or MESSAGES.get(u.code, u.code)}
        out["source"] = "unavailable"
    out["warnings"] += [w for w in data.warnings if w not in out["warnings"]]
    return out


def _row(ctx, spec, key, cur, prev, metric):
    row = spec.make(key)
    row["cur"] = metrics_of(cur)
    if ctx.compare is None:
        row["prev"] = row["change"] = None
    else:
        row["prev"] = metrics_of(prev)
        row["change"] = change(row["cur"][metric], row["prev"][metric], metric)
    return row


def serp(q):
    return f"https://www.bing.com/search?q={quote_plus(q)}"


def _stamp(ctx):
    return ctx.memo.get("stamp") or f"{ctx.through}:{ctx.earliest}"


def _clusters(ctx):
    if "clusters" not in ctx.memo:
        ctx.memo["clusters"] = list(TopicCluster.objects.filter(site=ctx.site))
    return ctx.memo["clusters"]


def _groups(ctx):
    if "groups" not in ctx.memo:
        ctx.memo["groups"] = list(ContentGroup.objects.filter(site=ctx.site))
    return ctx.memo["groups"]


def _compiled(ctx, objs, warnings, kind):
    return compiled_rules(ctx.site, objs, warnings, kind, _stamp(ctx), ctx.memo)


def priority_query(ctx):
    if "prio_q" not in ctx.memo:
        objs = [c for c in _clusters(ctx) if c.priority]
        preds = [qp for _, qp, _ in _compiled(ctx, objs, [], "") if qp is not None]
        ctx.memo["prio_q"] = memo(lambda q: any(p(q) for p in preds)) if preds else (lambda q: False)
    return ctx.memo["prio_q"]


def priority_page(ctx):
    if "prio_p" not in ctx.memo:
        ctx.memo["prio_p"] = priority_pages(ctx.site, ctx.range)
    return ctx.memo["prio_p"]


def tracked_set(ctx):
    if "tracked" not in ctx.memo:
        ctx.memo["tracked"] = set(Keyword.objects.filter(site=ctx.site).values_list("text", flat=True))
    return ctx.memo["tracked"]


def _query_make(ctx):
    prio, tracked = priority_query(ctx), tracked_set(ctx)

    def make(q):
        return {"key": q, "label": q, "filter": f"query:equals:{q}", "priority": prio(q),
                "tracked": q in tracked, "serp": serp(q)}

    return make


def _page_make(ctx):
    def make(p):
        return {"key": p, "label": url_path(p), "url": p, "filter": f"page:equals:{p}",
                "priority": priority_page(ctx)(p)}

    return make


def _synced(ctx, source):
    model = {"page_week": BingPageWeek, "query_page_week": BingQueryPageWeek}.get(source)
    if model is not None and not model.objects.filter(site=ctx.site).exists():
        raise Unavailable("not_synced")


def _need(ctx, data, need):
    src = choose(ctx.filters.levels, need)
    _synced(ctx, src)
    data.note(src)
    return src


def spec_queries(ctx, data):
    src = _need(ctx, data, "query")
    cur, prev = data.keyed(src, ("query",))
    return Spec(src, merge(cur, prev), _query_make(ctx), label=lambda q: q)


def spec_pages(ctx, data):
    src = _need(ctx, data, "page")
    cur, prev = data.keyed(src, ("page",))
    return Spec(src, merge(cur, prev), _page_make(ctx), label=url_path)


def _fold_members(rows, members, stores):
    for key, a in rows.items():
        for slot, test in members:
            if test(key):
                add_into(stores, slot, *a)


def _rule_rows(ctx, data, src, compiled, kind):
    primary = "query" if kind == "cluster" else "page"
    simple = [(o, qp if primary == "query" else pp) for o, qp, pp in compiled
              if (pp if primary == "query" else qp) is None]
    mixed = [(o, qp, pp) for o, qp, pp in compiled if (pp if primary == "query" else qp) is not None]
    cur, prev = {}, ({} if ctx.compare is not None else None)
    used = []
    if simple:
        c, p = data.keyed(src, (primary,))
        used.append(src)
        members = [(o.id, t if t is not None else (lambda k: True)) for o, t in simple]
        _fold_members(c, members, cur)
        if prev is not None:
            _fold_members(p, members, prev)
    if mixed:
        _synced(ctx, "query_page_week")
        data.note("query_page_week")
        c, p = data.keyed("query_page_week", ("query", "page"))
        used.append("query_page_week")
        members = []
        for o, qp, pp in mixed:
            members.append((o.id, lambda k, a=qp, b=pp: (a is None or a(k[0])) and (b is None or b(k[1]))))
        _fold_members(c, members, cur)
        if prev is not None:
            _fold_members(p, members, prev)
    return "+".join(dict.fromkeys(used)) or src, cur, prev


def spec_clusters(ctx, data):
    clusters = _clusters(ctx)
    if not clusters:
        raise Unavailable("no_clusters")
    src = _need(ctx, data, "query")
    compiled = _compiled(ctx, clusters, data.warnings, "Topic")
    source, cur, prev = _rule_rows(ctx, data, src, compiled, "cluster")
    by_id = {o.id: o for o, _, _ in compiled}

    def make(cid):
        o = by_id[cid]
        return {"id": o.id, "auto": False, "key": o.name, "label": o.name, "filter": f"cluster:{o.id}",
                "priority": o.priority}

    items = [(o.id, cur.get(o.id), prev.get(o.id) if prev is not None else None) for o, _, _ in compiled]
    return Spec(source, items, make, label=lambda cid: by_id[cid].name)


def _rest(url):
    m = _HOST.match(url)
    return url[m.end():] if m else url


def _folders(pages):
    segs = set()
    for p in pages:
        r = _rest(p)
        k = r.find("/", 1) if r.startswith("/") else -1
        if k > 1:
            segs.add(r[1:k])
    return segs


def _folder_of(page, segs):
    r = _rest(page)
    if not r.startswith("/"):
        return None
    k = r.find("/", 1)
    seg = r[1:k] if k > 1 else r[1:]
    return seg if seg in segs and (k > 1 or "?" not in r) else None


def _auto_group_filter(seg, segs):
    if seg is not None:
        return f"page:regex:^https?://[^/]+/{re.escape(seg)}(/|$)"
    if not segs:
        return "page:regex:^https?://"
    alt = "|".join(re.escape(s) for s in sorted(segs))
    return f"page:not_regex:^https?://[^/]+/({alt})(/|$)"


def spec_groups(ctx, data):
    src = _need(ctx, data, "page")
    groups = _groups(ctx)
    if groups:
        compiled = _compiled(ctx, groups, data.warnings, "Section")
        source, cur, prev = _rule_rows(ctx, data, src, compiled, "group")
        by_id = {o.id: o for o, _, _ in compiled}

        def make(gid):
            o = by_id[gid]
            return {"id": o.id, "auto": False, "key": o.name, "label": o.name, "filter": f"group:{o.id}",
                    "priority": o.priority}

        items = [(o.id, cur.get(o.id), prev.get(o.id) if prev is not None else None) for o, _, _ in compiled]
        return Spec(source, items, make, label=lambda gid: by_id[gid].name, extra={"auto": False})
    pc, pp = data.keyed(src, ("page",))
    segs = _folders(list(pc) + list(pp or {}))
    cur, prev = {}, ({} if pp is not None else None)
    for rows, store in ((pc, cur), (pp, prev)):
        for page, a in (rows or {}).items():
            seg = _folder_of(page, segs)
            add_into(store, "/" if seg is None else f"/{seg}/", *a)

    def make(label):
        seg = None if label == "/" else label[1:-1]
        return {"id": None, "auto": True, "key": label, "label": label, "filter": _auto_group_filter(seg, segs),
                "priority": False}

    return Spec(src, merge(cur, prev), make, label=lambda k: k, extra={"auto": True})


def spec_new(ctx, data, kind):
    if ctx.compare is None:
        raise Unavailable("no_comparison")
    dim = "page" if kind == "pages" else "query"
    src = _need(ctx, data, dim)
    cur, prev = data.keyed(src, (dim,))
    items = []
    for k, a in cur.items():
        p = prev.get(k)
        if a[1] > 0 and (p is None or p[1] == 0):
            items.append((k, a, p))
    items.sort(key=lambda x: (-x[1][1], -x[1][0]))
    if dim == "query":
        return Spec(src, items, _query_make(ctx), label=lambda q: q, extra={"kind": kind})
    return Spec(src, items, _page_make(ctx), label=url_path, extra={"kind": kind})


def spec_tracked(ctx, data):
    src = _need(ctx, data, "query")
    kws = list(Keyword.objects.filter(site=ctx.site).select_related("group"))
    qpred = ctx.filters.query
    if qpred is not None:
        kws = [k for k in kws if qpred(k.text)]
    by_text = {k.text: k for k in kws}
    cur, prev = data.keyed(src, ("query",))
    prio = priority_query(ctx)
    items = [(k.text, cur.get(k.text), prev.get(k.text) if prev is not None else None) for k in kws]

    def make(text):
        k = by_text[text]
        return {"key": text, "label": text, "group": k.group.name if k.group else "", "volume": k.volume,
                "tracked": True, "filter": f"query:equals:{text}",
                "priority": bool(k.group and k.group.priority) or prio(text), "serp": serp(text)}

    return Spec(src, items, make, label=lambda t: t)


SPECS = {"clusters": spec_clusters, "groups": spec_groups, "queries": spec_queries, "pages": spec_pages,
         "tracked": spec_tracked}


def _ranked(ctx, data, section, tab, metric):
    if section in ("new_queries", "new_pages"):
        spec = spec_new(ctx, data, section[4:])
        return spec, spec.items, None
    spec = SPECS[section](ctx, data)
    if section == "tracked":
        ranked, notice = rank_tracked(ctx, spec.items, tab, metric)
    else:
        ranked, notice = rank(ctx, spec.items, tab, metric)
    return spec, ranked, notice


def _list_section(ctx, section, tab, metric, limit):
    tab = tab if tab in TABS else "all"
    metric = _metric(metric)
    limit = _clamp(limit, 1, 100, 10)

    def fn(data):
        spec, ranked, notice = _ranked(ctx, data, section, tab, metric)
        rows = [_row(ctx, spec, k, c, p, metric) for k, c, p in ranked[:limit]]
        payload = {"tab": tab, "metric": metric, "total_rows": len(ranked), "rows": rows, "notice": notice}
        payload.update(spec.extra)
        return spec.source, payload

    return _run(ctx, section, fn)


def clusters(ctx, tab="all", metric="clicks", limit=10):
    return _list_section(ctx, "clusters", tab, metric, limit)


def groups(ctx, tab="all", metric="clicks", limit=10):
    return _list_section(ctx, "groups", tab, metric, limit)


def queries(ctx, tab="all", metric="clicks", limit=10):
    return _list_section(ctx, "queries", tab, metric, limit)


def pages(ctx, tab="all", metric="clicks", limit=10):
    return _list_section(ctx, "pages", tab, metric, limit)


def tracked(ctx, tab="all", metric="clicks", limit=10):
    return _list_section(ctx, "tracked", tab, metric, limit)


def new_rankings(ctx, kind="queries", metric="clicks", limit=10):
    kind = "pages" if kind == "pages" else "queries"
    metric = _metric(metric)
    limit = _clamp(limit, 1, 100, 10)

    def fn(data):
        spec = spec_new(ctx, data, kind)
        rows = [_row(ctx, spec, k, c, p, metric) for k, c, p in spec.items[:limit]]
        return spec.source, {"kind": kind, "metric": metric, "total_rows": len(spec.items), "rows": rows}

    return _run(ctx, "new", fn)


def _in(dates, start, end):
    return [d for d in dates if start <= d <= end]


def _sum(store, keys):
    total = None
    for k in keys:
        a = store.get(k)
        if a is not None:
            if total is None:
                total = [0, 0, 0.0, 0]
            for n in range(4):
                total[n] += a[n]
    return total


def _series(aggs):
    out = {m: [] for m in METRICS}
    for a in aggs:
        m = metrics_of(a) if a is not None else None
        for k in out:
            out[k].append(m[k] if m else None)
    return out


def _chart_data(ctx, data):
    src = choose(ctx.filters.levels, None)
    if src == "site_day":
        days = {}
        for d, _, c, i, pw, pi in data.stream("site_day"):
            add_into(days, d, c, i, 0.0, 0)
        pos = {}
        for w, _, c, i, pw, pi in data.stream("page_week"):
            add_into(pos, w, 0, 0, pw, pi)
        have_days, weeks = data.days() | set(days), set(pos)

        def agg(r, with_pos):
            ds = _in(have_days, r.start, r.end)
            if not ds:
                return None
            a = _sum(days, ds) or [0, 0, 0.0, 0]
            if with_pos:
                p = _sum(pos, _in(weeks, r.start, r.end))
                if p:
                    a[2], a[3] = p[2], p[3]
            return a

        return "site_day+page_week", agg
    _synced(ctx, src)
    store = {}
    for w, _, c, i, pw, pi in data.stream(src):
        add_into(store, w, c, i, pw, pi)
    weeks = data.weeks() | set(store)

    def agg(r, with_pos):
        ws = _in(weeks, r.start, r.end)
        return (_sum(store, ws) or [0, 0, 0.0, 0]) if ws else None

    return src, agg


def chart(ctx):
    def fn(data):
        src, agg = _chart_data(ctx, data)
        daily = ctx.granularity == "day"
        if daily and src.startswith("site_day") and "position" in ctx.state.metrics:
            data.warn(DAY_POSITION)
        tr, tc = (ctx.range, ctx.compare) if src.startswith("site_day") else weekly(ctx)[:2]
        cur_t = agg(tr, True)
        payload = {
            "buckets": _bucket_json(ctx.buckets),
            "prev_buckets": None,
            "series": {"cur": _series([agg(b, not daily) for b in ctx.buckets]), "prev": None},
            "totals": {"cur": metrics_of(cur_t), "prev": None, "change": None},
        }
        if ctx.compare is not None:
            pbs = ctx.prev_buckets
            payload["prev_buckets"] = _bucket_json(pbs, partial=False)
            payload["series"]["prev"] = _series([agg(b, not daily) if b else None for b in pbs])
            prev_m = metrics_of(agg(tc, True))
            cur_m = payload["totals"]["cur"]
            payload["totals"]["prev"] = prev_m
            payload["totals"]["change"] = {m: change(cur_m[m], prev_m[m], m) for m in METRICS}
        return src, payload

    return _run(ctx, "chart", fn)


def weekly_buckets(ctx):
    return week_buckets(weekly(ctx)[0]) if ctx.granularity == "day" else list(ctx.buckets)


def _weekly_payload(ctx, buckets, series_fn):
    payload = {"buckets": _bucket_json(buckets), "prev_buckets": None,
               "series": {"cur": series_fn(buckets), "prev": None}}
    _, wcomp, wshift = weekly(ctx)
    if wcomp is not None:
        pbs = compare_buckets(buckets, wshift, wcomp)
        payload["prev_buckets"] = _bucket_json(pbs, partial=False)
        payload["series"]["prev"] = series_fn(pbs)
    return payload


def _brand_pred(ctx):
    brand = brand_predicate(ctx.site)
    if brand is None:
        raise Unavailable("no_brand")
    try:
        return cached_pred(ctx.site, "query", brand_key(ctx.site), brand, _stamp(ctx), ctx.memo)
    except SlowRegex:
        raise Unavailable("slow_brand") from None


def _branded_weeks(ctx, data, metric):
    brand = _brand_pred(ctx)
    levels = ctx.filters.levels
    src = _need(ctx, data, "query")
    mi = 0 if metric == "clicks" else 1
    b, nb = defaultdict(int), defaultdict(int)
    try:
        for w, q, c, i, pw, pi in data.stream(src, ("query",)):
            v = c if mi == 0 else i
            if brand(q):
                b[w] += v
            else:
                nb[w] += v
    except SlowRegex:
        raise Unavailable("slow_brand") from None
    totals = data.week_totals() if not levels else {}
    weeks = {}
    for w in data.weeks() | set(b) | set(nb):
        vb, vn = b.get(w, 0), nb.get(w, 0)
        if not levels and w in totals:
            total = totals[w][mi]
            weeks[w] = (vb, vn, max(0, total - vb - vn), max(total, vb + vn))
        else:
            weeks[w] = (vb, vn, 0, vb + vn)
    return ("site_day+" + src) if not levels else src, weeks


def _tuple_sum(weeks, start, end, width):
    keys = _in(weeks, start, end)
    if not keys:
        return None
    out = [0] * width
    for k in keys:
        for n in range(width):
            out[n] += weeks[k][n]
    return out


def branded(ctx, metric="clicks"):
    metric = _metric(metric, ("clicks", "impressions"))

    def fn(data):
        src, weeks = _branded_weeks(ctx, data, metric)

        def series(ranges):
            out = {k: [] for k in BRAND_KEYS}
            for r in ranges:
                vals = _tuple_sum(weeks, r.start, r.end, 3) if r else None
                for n, k in enumerate(BRAND_KEYS):
                    out[k].append(vals[n] if vals else None)
            return out

        def totals(r):
            t = _tuple_sum(weeks, r.start, r.end, 4) or [0, 0, 0, 0]
            return dict(zip(BRAND_KEYS + ("total",), t))

        def share(t):
            return {k: (round(t[k] / t["total"], 4) if t["total"] else None) for k in BRAND_KEYS}

        wk, wcomp, _ = weekly(ctx)
        cur_t = totals(wk)
        payload = {"metric": metric, **_weekly_payload(ctx, weekly_buckets(ctx), series),
                   "totals": {"cur": cur_t, "prev": None}, "share": {"cur": share(cur_t), "prev": None},
                   "change": None, "hidden": not ctx.filters.levels}
        if wcomp is not None:
            prev_t = totals(wcomp)
            payload["totals"]["prev"] = prev_t
            payload["share"]["prev"] = share(prev_t)
            payload["change"] = {k: change(cur_t[k], prev_t[k], metric) for k in BRAND_KEYS}
        return src, payload

    return _run(ctx, "branded", fn)


def _bucket_index(p):
    if not p:
        return None
    if p <= 3:
        return 1
    if p <= 10:
        return 2
    if p <= 20:
        return 3
    return 4


def _count_weeks(ctx, data):
    src = _need(ctx, data, "query")
    f = ctx.filters
    counts = defaultdict(lambda: [0, 0, 0, 0, 0])
    if src == "query_week" and f.query is None:
        qs = BingQueryWeek.objects.filter(site=ctx.site, impressions__gt=0).filter(data.span("week"))
        if f.positions:
            qs = qs.filter(f.pos_q())
        rows = qs.order_by().values("week").annotate(
            n=Count("id"), b1=Count("id", filter=Q(position__gt=0, position__lte=3)),
            b2=Count("id", filter=Q(position__gt=3, position__lte=10)),
            b3=Count("id", filter=Q(position__gt=10, position__lte=20)),
            b4=Count("id", filter=Q(position__gt=20)),
        )
        for r in rows:
            counts[r["week"]] = [r["n"], r["b1"], r["b2"], r["b3"], r["b4"]]
        return src, counts
    agg = {}
    for w, q, c, i, pw, pi in data.stream(src, ("query",)):
        add_into(agg, (w, q), c, i, pw, pi)
    for (w, q), (c, i, pw, pi) in agg.items():
        if i > 0:
            row = counts[w]
            row[0] += 1
            b = _bucket_index(pw / pi if pi else None)
            if b:
                row[b] += 1
    return src, counts


def _mean_counts(counts, weeks, start, end):
    ws = _in(weeks, start, end)
    if not ws:
        return None
    total = [0] * 5
    for w in ws:
        row = counts.get(w)
        if row:
            for k in range(5):
                total[k] += row[k]
    return [t / len(ws) for t in total]


def query_counting(ctx):
    def fn(data):
        src, counts = _count_weeks(ctx, data)
        weeks = data.weeks() | set(counts)
        buckets = weekly_buckets(ctx)
        single = ctx.granularity != "month"

        def series(ranges):
            out = {k: [] for k in COUNT_BUCKETS}
            for r in ranges:
                m = _mean_counts(counts, weeks, r.start, r.end) if r else None
                for n, key in enumerate(COUNT_BUCKETS):
                    if m is None:
                        out[key].append(None)
                    else:
                        out[key].append(int(round(m[n])) if single else round(m[n], 1))
            return out

        def avg(r):
            m = _mean_counts(counts, weeks, r.start, r.end)
            return {key: (round(m[n], 1) if m else None) for n, key in enumerate(COUNT_BUCKETS)}

        wk, wcomp, _ = weekly(ctx)
        cur_avg = avg(wk)
        top = src == "query_week" and any(counts[w][0] >= TOP for w in counts)
        payload = {**_weekly_payload(ctx, buckets, series), "avg": {"cur": cur_avg, "prev": None},
                   "change": None, "per": "week", "capped": top}
        if wcomp is not None:
            prev_avg = avg(wcomp)
            payload["avg"]["prev"] = prev_avg
            payload["change"] = {k: change(cur_avg[k], prev_avg[k], "count") for k in COUNT_BUCKETS}
        return src, payload

    return _run(ctx, "counting", fn)


def _sort_entries(ctx, spec, entries, sort, desc, metric):
    if sort == "label":
        def keyf(e):
            return spec.label(e[0]).lower()
    elif sort == "change":
        prop = "pct" if ctx.state.change == "pct" else "abs"
        if ctx.compare is None:
            def keyf(e):
                return None
        else:
            def keyf(e):
                cur, prev = metrics_of(e[1]), metrics_of(e[2])
                return change(cur[metric], prev[metric], metric)[prop]
    else:
        def keyf(e):
            return val(e[1], sort)
    keyed = [(keyf(e), e) for e in entries]
    have = [x for x in keyed if x[0] is not None]
    have.sort(key=lambda x: x[0], reverse=desc)
    return [e for _, e in have] + [e for v, e in keyed if v is None]


def _expand_rows(ctx, data, section, tab, metric, sort, desc, search):
    spec, ranked, notice = _ranked(ctx, data, section, tab, metric)
    capped = len(ranked) > MAX_ROWS
    entries = ranked[:MAX_ROWS]
    if search:
        s = search.lower()
        entries = [e for e in entries if s in spec.label(e[0]).lower()]
    if sort not in SORTS and (tab != "all" or section.startswith("new_")):
        return spec, entries, notice, capped, None, None
    sort = sort if sort in SORTS else metric
    if desc is None:
        desc = sort not in ("label", "position")
    if tab != "all" or sort != metric or desc != (metric != "position"):
        entries = _sort_entries(ctx, spec, entries, sort, desc, metric)
    return spec, entries, notice, capped, sort, desc


def expand(ctx, section, tab="all", metric="clicks", sort=None, desc=None, search="", page=1, per=100):
    if section not in EXPAND_SECTIONS:
        raise StateError(f"Unknown section {section}.")
    tab = tab if tab in TABS else "all"
    metric = _metric(metric)
    per = _clamp(per, 1, 500, 100)
    search = (search or "").strip()
    name = "new" if section.startswith("new_") else section

    def fn(data):
        spec, entries, notice, capped, s, d = _expand_rows(ctx, data, section, tab, metric, sort, desc, search)
        pages_n = max(1, math.ceil(len(entries) / per))
        pg = _clamp(page, 1, pages_n, 1)
        chunk = entries[(pg - 1) * per: pg * per]
        cols = COLUMNS if section != "tracked" else ["label", "group", "volume"] + COLUMNS[1:]
        payload = {"tab": tab, "metric": metric, "sort": s, "dir": None if d is None else ("desc" if d else "asc"),
                   "search": search, "page": pg, "per": per, "pages": pages_n, "total_rows": len(entries),
                   "capped": capped, "columns": cols, "notice": notice,
                   "rows": [_row(ctx, spec, k, c, p, metric) for k, c, p in chunk]}
        if name == "new":
            payload["kind"] = section[4:]
        else:
            payload.update(spec.extra)
        return spec.source, payload

    return _run(ctx, name, fn)


FIRST_COLUMN = {
    "queries": "Query", "pages": "Page", "clusters": "Topic", "groups": "Section",
    "tracked": "Keyword", "new_queries": "Query", "new_pages": "Page",
}


def _pct(v):
    return "" if v is None else f"{v * 100:.2f}%"


def _pos(v):
    return "" if v is None else f"{v:.1f}"


def _cells(m):
    return [m["clicks"], m["impressions"], _pct(m["ctr"]), _pos(m["position"])]


PREV_HEADER = ["Previous clicks", "Previous impressions", "Previous CTR", "Previous position"]


def export_rows(ctx, section, tab="all", metric="clicks", sort=None, desc=None, search=""):
    if section not in EXPORT_SECTIONS:
        raise StateError(f"Unknown section {section}.")
    has_cmp = ctx.compare is not None
    if section == "chart":
        return _export_chart(ctx)
    if section == "branded":
        return _export_branded(ctx, metric)
    if section == "counting":
        return _export_counting(ctx)
    tab = tab if tab in TABS else "all"
    metric = _metric(metric)
    header = [FIRST_COLUMN[section]] + (["Group"] if section == "tracked" else [])
    header += ["Clicks", "Impressions", "CTR", "Position"] + (PREV_HEADER if has_cmp else [])
    data = Data(ctx)
    try:
        spec, entries, _, _, _, _ = _expand_rows(ctx, data, section, tab, metric, sort, desc, (search or "").strip())
    except Unavailable:
        return header, []

    def rows():
        for key, cur, prev in entries:
            first = [key] if section in ("pages", "new_pages") else [spec.label(key)]
            if section == "tracked":
                first.append(spec.make(key)["group"])
            line = first + _cells(metrics_of(cur))
            if has_cmp:
                line += _cells(metrics_of(prev))
            yield line

    return header, rows()


def _export_chart(ctx):
    out = chart(ctx)
    has_cmp = ctx.compare is not None
    header = ["Date", "Clicks", "Impressions", "CTR", "Position"] + (["Previous date"] + PREV_HEADER if has_cmp else [])
    if out["unavailable"]:
        return header, []
    cur, prev = out["series"]["cur"], out["series"]["prev"]
    lines = []
    for n, b in enumerate(out["buckets"]):
        line = [b["start"], cur["clicks"][n], cur["impressions"][n], _pct(cur["ctr"][n]), _pos(cur["position"][n])]
        if has_cmp:
            pb = out["prev_buckets"][n]
            line += [pb["start"] or "", prev["clicks"][n], prev["impressions"][n], _pct(prev["ctr"][n]),
                     _pos(prev["position"][n])]
        lines.append(["" if v is None else v for v in line])
    return header, lines


def _export_branded(ctx, metric):
    out = branded(ctx, metric)
    header = ["Date", "Branded", "Non-branded", "Other"]
    if out["unavailable"]:
        return header, []
    s = out["series"]["cur"]
    return header, [[b["start"]] + ["" if s[k][n] is None else s[k][n] for k in BRAND_KEYS]
                    for n, b in enumerate(out["buckets"])]


def _export_counting(ctx):
    out = query_counting(ctx)
    header = ["Date", "Total", "1-3", "4-10", "11-20", "21+"]
    if out["unavailable"]:
        return header, []
    s = out["series"]["cur"]
    return header, [[b["start"]] + ["" if s[k][n] is None else s[k][n] for k in COUNT_BUCKETS]
                    for n, b in enumerate(out["buckets"])]


def _default_granularity(ctx, raw):
    return resolve_granularity(replace(ctx.state, granularity=None), raw, bool(ctx.state.filters))


def meta(ctx):
    site, state = ctx.site, ctx.state
    raw = ctx.memo.get("raw") or resolve_range(state, ctx.through, ctx.floor)
    canon = replace(state, granularity=None if ctx.granularity == _default_granularity(ctx, raw) else ctx.granularity,
                    warnings=())
    presets = []
    for p in PRESETS:
        if p["id"] == "custom":
            presets.append({**p, "start": None, "end": None})
            continue
        r = preset_range(p["id"], ctx.through)
        presets.append({"id": p["id"], "label": preset_label(p["id"], ctx.through), "group": p["group"],
                        "start": _iso(r.start), "end": _iso(r.end)})
    compare_options = []
    for mode, label in (("off", "Disabled"), ("prev", "Previous Period"), ("yoy", "Year Over Year"),
                        ("pm", "Previous Month"), ("custom", "Custom")):
        r = None
        if mode in ("prev", "yoy", "pm"):
            r = comparison_range(replace(state, compare=mode), ctx.range)
        elif mode == "custom" and state.compare == "custom":
            r = ctx.compare
        compare_options.append({"id": mode, "label": label, "start": _iso(r.start) if r else None,
                                "end": _iso(r.end) if r else None})
    user = ctx.user
    saved = []
    if user is not None and getattr(user, "is_authenticated", False):
        for sf in SavedFilter.objects.filter(user=user).filter(Q(site=site) | Q(site__isnull=True)).select_related("site"):
            saved.append({"id": sf.id, "name": sf.name, "site": sf.site.domain if sf.site else None,
                          "params": sf.params})
    weeks = BingQueryWeek.objects.filter(site=site).order_by("-week").values_list("week", flat=True)
    last_week = weeks.first()
    return {
        "site": {"domain": site.domain, "name": site.name, "gsc": bool(site.gsc_property),
                 "bing": bool(site.bing_site_url), "ga4": bool(site.ga4_property)},
        "through": _iso(ctx.through),
        "earliest": _iso(ctx.earliest),
        "min_date": _iso(ctx.floor),
        "query": state_to_query(canon),
        "state": {"range": state.range_id, "start": _iso(state.start), "end": _iso(state.end), "g": ctx.granularity,
                  "cmp": state.compare, "cstart": _iso(state.cstart), "cend": _iso(state.cend),
                  "mw": state.match_weekdays, "chg": state.change, "trend": state.trend, "m": list(state.metrics),
                  "f": [f.raw for f in state.filters]},
        "range": _range_info(ctx),
        "compare": _compare_info(ctx),
        "granularities": ctx.granularities,
        "weekly": True,
        "week": {"last": _iso(last_week), "covers": _cover_info(last_week)},
        "presets": presets,
        "compare_options": compare_options,
        "chips": ctx.filters.chips,
        "clusters": [{"id": c.id, "name": c.name, "priority": c.priority} for c in _clusters(ctx)],
        "groups": [{"id": g.id, "name": g.name, "priority": g.priority} for g in _groups(ctx)],
        "saved_filters": saved,
        "brand_configured": brand_predicate(site) is not None,
        "warnings": list(ctx.warnings),
    }


def _cover_info(week):
    if week is None:
        return None
    a, b = covered(week)
    return {"start": _iso(a), "end": _iso(b)}

