import math
from datetime import timedelta

from django.db.models import Exists, F, FloatField, OuterRef

from tracker.analytics.data import Sum, add_into
from tracker.models import GscQueryDay, GscQueryPageDay

from . import common as C
from . import rules
from .striking import by_query, order, page_tops, pair_source, pick_sort, plain
from .words import page_url

SORTS = ("label", "clicks", "impressions", "pages", "split", "impact", "level")
LEVELS = ("all", "high", "medium", "low")
LEVEL_RANK = {"high": 3, "medium": 2, "low": 1}
# split at or above this is serious
SPLIT_HIGH = 0.3
# best CTR needs this many impressions
CTR_MIN_IMPRESSIONS = 10
TREND_PAGES = 8


def _sum(aggs):
    t = [0, 0, 0.0, 0]
    for a in aggs:
        t[0] += a[0]
        t[1] += a[1]
        t[2] += a[2]
        t[3] += a[3]
    return t


def competing(pages, total, share):
    if not total:
        return []
    out = [(p, a) for p, a in pages if a[1] * 100 >= share * total]
    out.sort(key=lambda x: (-x[1][1], -x[1][0], x[0]))
    return out


def impact_of(comp, total):
    best = max((a[0] / a[1] for _, a in comp if a[1] >= CTR_MIN_IMPRESSIONS), default=0.0)
    return round(max(0.0, best * total[1] - total[0]))


def levels(conflicts, prio_q, prio_p):
    sizes = sorted((c["total"][1] for c in conflicts), reverse=True)
    cut = sizes[math.ceil(len(sizes) / 4) - 1] if sizes else 0
    for c in conflicts:
        big = c["total"][1] >= cut
        wide = c["split"] >= SPLIT_HIGH
        prio = prio_q(c["query"]) or any(prio_p(p) for p, _ in c["pages"])
        if prio or (wide and big):
            c["level"] = "high"
        elif wide or big:
            c["level"] = "medium"
        else:
            c["level"] = "low"


# jump links are not rivals
def _one_page(store, name):
    if store is None or not any("#" in p for _, p in store):
        return store
    out = {}
    for (q, p), a in store.items():
        add_into(out, (q, name(page_url(p))), *a)
    return out


def _conflicts(ctx, data, share, mi):
    C.web_only(ctx)
    src = pair_source(ctx, data)
    name = data.page_name(("page",)) or data.moves.name
    cur, prev = (_one_page(store, name) for store in data.keyed(src, ("query", "page")))
    # query level: sitelinks count once
    qcur, qprev = data.keyed(C.need(ctx, "query", data), ("query",))
    prev_tot = {}
    if prev is not None:
        for (q, _), a in prev.items():
            add_into(prev_tot, q, *a)
    out = []
    for q, pages in by_query(cur).items():
        if len(pages) < 2:
            continue
        summed = _sum(a for _, a in pages)
        qa = qcur.get(q)
        total = qa or summed
        if total[1] < mi:
            continue
        comp = competing(pages, summed[1], share)
        if len(comp) < 2:
            continue
        before = None
        if prev is not None:
            before = qprev.get(q) if qa is not None else prev_tot.get(q)
        out.append({"query": q, "total": total, "summed": summed[1], "prev": before, "pages": comp,
                    "split": comp[1][1][1] / summed[1], "impact": impact_of(comp, total)})
    levels(out, C.priority_query(ctx), C.priority_page(ctx))
    return src, out, cur


def _clean(ctx, rows, noise):
    pages = {c["query"]: [p for p, _ in c["pages"]] for c in rows}
    bad, hidden = rules.clean(ctx, pages, pages.get, noise)
    return [c for c in rows if c["query"] not in bad], hidden


def _sorted(ctx, rows, sort, desc):
    sort, desc = pick_sort(sort, desc, SORTS, "impact")
    keys = {
        "label": lambda c: c["query"].lower(),
        "clicks": lambda c: c["total"][0],
        "impressions": lambda c: c["total"][1],
        "pages": lambda c: len(c["pages"]),
        "split": lambda c: c["split"],
        "impact": lambda c: c["impact"],
        "level": lambda c: LEVEL_RANK[c["level"]],
    }
    rows = order(rows, sort, desc, keys[sort], lambda c: c["query"], lambda c: c["total"][1])
    return rows, sort, desc


def _searched(rows, search):
    if not search:
        return rows
    s = search.lower()
    return [c for c in rows if s in c["query"].lower()]


def _row(ctx, c, tops):
    q, total = c["query"], c["total"]
    row = C.query_info(ctx, q)
    row["cur"] = C.metrics_of(total)
    if ctx.compare is None:
        row["prev"] = row["change"] = None
    else:
        row["prev"] = C.metrics_of(c["prev"])
        row["change"] = C.change(total[0], (c["prev"] or (0,))[0], "clicks")
    row["split"] = round(c["split"], 4)
    row["impact"] = c["impact"]
    row["level"] = c["level"]
    row["pages"] = [{**C.page_info(ctx, p), "cur": C.metrics_of(a), "share": round(a[1] / c["summed"], 4),
                     "top_query": tops.get(p)} for p, a in c["pages"]]
    return row


def cannibal(ctx, share=10, mi=10, level="all", sort=None, desc=None, search="", page=1, per=100, noise=False):
    level = level if level in LEVELS else "all"
    search = (search or "").strip()

    def fn(data):
        src, conflicts, cur = _conflicts(ctx, data, share, mi)
        conflicts, hidden = _clean(ctx, conflicts, noise)
        rows = _searched(conflicts, search)
        counts = {k: 0 for k in LEVELS}
        for c in rows:
            counts["all"] += 1
            counts[c["level"]] += 1
        if level != "all":
            rows = [c for c in rows if c["level"] == level]
        rows, s, d = _sorted(ctx, rows, sort, desc)
        chunk, pg = C.paginate(rows, page, per)
        tops = page_tops(ctx, data, cur) if chunk else {}
        return src, {
            "params": {"share": plain(share), "mi": mi, "level": level},
            "brand_set": C.brand_test(ctx) is not None,
            "counts": counts, "hidden": hidden,
            "sort": s, "dir": "desc" if d else "asc",
            "pagination": pg,
            "rows": [_row(ctx, c, tops) for c in chunk],
        }

    return C.run(ctx, "cannibal", fn)


EXPORT_HEADER = ["Query", "Level", "Possible extra clicks", "Page", "Clicks", "Impressions", "CTR", "Position",
                 "Share of impressions", "Page's top query"]


def export_rows(ctx, share=10, mi=10, level="all", sort=None, desc=None, search="", noise=False):
    data = C.Data(ctx)
    try:
        _, conflicts, cur = _conflicts(ctx, data, share, mi)
    except C.Unavailable:
        return EXPORT_HEADER, []
    rows = _searched(_clean(ctx, conflicts, noise)[0], (search or "").strip())
    if level in LEVELS and level != "all":
        rows = [c for c in rows if c["level"] == level]
    rows, _, _ = _sorted(ctx, rows, sort, desc)
    tops = page_tops(ctx, data, cur) if rows else {}

    def lines():
        for c in rows:
            for p, a in c["pages"]:
                m = C.metrics_of(a)
                yield [c["query"], c["level"].capitalize(), c["impact"], p, m["clicks"], m["impressions"], m["ctr"],
                       m["position"], f"{a[1] / c['summed'] * 100:.1f}%", tops.get(p)]

    return EXPORT_HEADER, lines()


def _pos_db(ctx, qs):
    f = ctx.filters
    if not (f.positions or f.position):
        return qs
    day = GscQueryDay.objects.filter(site_id=OuterRef("site_id"), date=OuterRef("date"),
                                     query=OuterRef("query")).filter(f.pos_q())
    return qs.filter(Exists(day))


def _bucket_index(ctx):
    idx = {}
    for k, b in enumerate(ctx.buckets):
        d = b.start
        while d <= b.end:
            idx[d] = k
            d += timedelta(days=1)
    return idx


def trend(ctx, query, share=10):
    def fn(data):
        C.web_only(ctx)
        rng = ctx.range
        src = C.stored(data, "query_page_day", rng.start, rng.end)
        if ctx.filters.levels & {"country", "device"}:
            data.warn("The trend leaves out country and device filters.")
        f = ctx.filters
        store = {}
        if f.query is None or f.query(query):
            qs = GscQueryPageDay.objects.filter(site=ctx.site, query=query, date__gte=rng.start,
                                                date__lte=rng.end).order_by()
            qs = _pos_db(ctx, qs).values_list("date", "page").annotate(
                c=Sum("clicks"), i=Sum("impressions"),
                pw=Sum(F("position") * F("impressions"), output_field=FloatField()))
            for d, p, c, i, pw in data.fold((r for r in qs if f.page is None or f.page(r[1])), 1, 2):
                store[(d, p)] = (c or 0, i or 0, pw or 0.0)
        totals = {}
        for (_, p), (c, i, pw) in store.items():
            add_into(totals, p, c, i, pw, i)
        total = _sum(totals.values())
        comp = competing(list(totals.items()), total[1], share)[:TREND_PAGES]
        idx = _bucket_index(ctx)
        n = len(ctx.buckets)
        series = []
        for p, _ in comp:
            per = [[0, 0, 0.0] for _ in range(n)]
            for (d, page), (c, i, pw) in store.items():
                if page != p or d not in idx:
                    continue
                cell = per[idx[d]]
                cell[0] += c
                cell[1] += i
                cell[2] += pw
            series.append({"key": p, "clicks": [x[0] for x in per], "impressions": [x[1] for x in per],
                           "position": [round(x[2] / x[1], 1) if x[1] else None for x in per]})
        return src, {
            "query": query,
            "params": {"share": plain(share)},
            "g": ctx.granularity,
            "buckets": [{"start": b.start.isoformat(), "end": b.end.isoformat(), "partial": b.partial}
                        for b in ctx.buckets],
            "pages": [{**C.page_info(ctx, p), "cur": C.metrics_of(a), "share": round(a[1] / total[1], 4)}
                      for p, a in comp],
            "series": series,
        }

    return C.run(ctx, "cannibal", fn)
