from dataclasses import replace

from tracker.analytics.context import too_early
from tracker.analytics.data import add_into
from tracker.analytics.filters import compile_filters

from . import common as C
from . import plan, rules
from . import words as W
from .striking import bounds, merge_data, order, pick_sort, plain, position

DEFAULT_RANGE = (10, 100)
SORTS = ("label", "impressions", "before", "gained", "clicks", "position")
SHOWN = 10
NOTHING = (0, 0, 0.0, 0)


def _compared(ctx):
    if ctx.compare is None:
        raise C.Unavailable("no_comparison", ctx.short)
    # missing days fake a rise
    if ctx.earliest and ctx.compare.start < ctx.earliest:
        raise C.Unavailable("no_comparison", too_early(ctx.earliest))


# filters never hide a page
def _covered(ctx, data):
    whole = replace(ctx, compare=None, filters=compile_filters(ctx.site, (), ctx.user, ctx.range))
    only = C.Data(whole)
    queries, pairs = plan._tables(whole, only)
    merge_data(data, only)
    scale, r, mains = 28 / ctx.range.days, rules.rules(whole), plan._main_pages(queries, pairs)
    known, _ = plan.split(r, queries, mains, scale)
    return queries, mains, plan.site_pages(r, pairs, known, scale)


def _fold(rows, side):
    store = {}
    for r in rows:
        add_into(store, 1, *r[side])
    return store[1]


def _collect(ctx, data, lo, hi, mi, noise=False):
    C.web_only(ctx)
    _compared(ctx)
    src = C.need(ctx, "query", data)
    cur, prev = data.keyed(src, ("query",))
    queries, mains, pages = _covered(ctx, data)
    main = lambda q: mains.get(W.same(q))
    rows = []
    for q, a in cur.items():
        before = prev.get(q, NOTHING)
        if not a[3] or a[1] < mi or a[1] <= before[1] or not lo <= position(a) <= hi:
            continue
        seen = queries.get(q, a)
        alone, near = plan.no_page(pages, q, seen[2] / seen[3] if seen[3] else position(a))
        if alone:
            rows.append({"query": q, "impressions": a[1], "cur": a, "prev": before,
                         "closest": near or main(q)})
    bad, hidden = rules.clean(ctx, [r["query"] for r in rows], lambda q: [main(q)] if main(q) else (), noise)
    groups = plan.alike_groups(rules.rules(ctx), [r for r in rows if r["query"] not in bad])
    return src, [{"rows": g, "cur": _fold(g, "cur"), "prev": _fold(g, "prev")} for g in groups], hidden


def _gained(e):
    return e["cur"][1] - e["prev"][1]


def _entries(groups, sort, desc, search):
    s = search.lower()
    found = [g for g in groups if any(s in r["query"].lower() for r in g["rows"])]
    sort, desc = pick_sort(sort, desc, SORTS, "gained")
    label = lambda e: e["rows"][0]["query"]
    keys = {
        "label": lambda e: label(e).lower(),
        "impressions": lambda e: e["cur"][1],
        "before": lambda e: e["prev"][1],
        "gained": _gained,
        "clicks": lambda e: e["cur"][0],
        "position": lambda e: position(e["cur"]),
    }
    return order(found, sort, desc, keys[sort], label, lambda e: e["cur"][1]), sort, desc


def _numbers(e):
    return {"cur": C.metrics_of(e["cur"]), "prev": C.metrics_of(e["prev"]),
            "change": C.change(e["cur"][1], e["prev"][1], "impressions"), "gained": _gained(e)}


def _query(ctx, r):
    page = r["closest"]
    return {**C.query_info(ctx, r["query"]), **_numbers(r),
            "closest": {"key": page, "label": C.url_path(page)} if page else None}


def _row(ctx, e):
    shown = [_query(ctx, r) for r in e["rows"][:SHOWN]]
    return {**shown[0], **_numbers(e), "query_count": len(e["rows"]), "more_queries": len(e["rows"]) - len(shown),
            "queries": [{k: v for k, v in r.items() if k != "serp"} for r in shown]}


def _totals(entries):
    rows = [r for e in entries for r in e["rows"]]
    now, before = sum(r["cur"][1] for r in rows), sum(r["prev"][1] for r in rows)
    return {"queries": len(rows), "new": sum(not r["prev"][1] for r in rows), "clicks": sum(r["cur"][0] for r in rows),
            "impressions": now, "before": before, "gained": now - before}


def gems(ctx, pmin=10, pmax=100, mi=rules.MIN_IMPRESSIONS, sort=None, desc=None, search="", page=1, per=100,
         noise=False):
    lo, hi = bounds(pmin, pmax)

    def fn(data):
        src, groups, hidden = _collect(ctx, data, lo, hi, mi, noise)
        entries, s, d = _entries(groups, sort, desc, (search or "").strip())
        chunk, pg = C.paginate(entries, page, per)
        return src, {"params": {"pmin": plain(lo), "pmax": plain(hi), "mi": mi}, "totals": _totals(entries),
                     "hidden": hidden, "sort": s, "dir": "desc" if d else "asc", "pagination": pg,
                     "rows": [_row(ctx, e) for e in chunk]}

    return C.run(ctx, "gems", fn)


EXPORT_HEADER = ["Query", "Impressions", "Impressions before", "Impressions gained", "Clicks", "Position",
                 "Closest page", "Same topic as"]


def export_rows(ctx, pmin=10, pmax=100, mi=rules.MIN_IMPRESSIONS, sort=None, desc=None, search="", noise=False):
    lo, hi = bounds(pmin, pmax)
    try:
        _, groups, _ = _collect(ctx, C.Data(ctx), lo, hi, mi, noise)
    except C.Unavailable:
        return EXPORT_HEADER, []
    entries, _, _ = _entries(groups, sort, desc, (search or "").strip())
    return EXPORT_HEADER, [
        [r["query"], r["cur"][1], r["prev"][1], _gained(r), r["cur"][0], position(r["cur"]), r["closest"],
         e["rows"][0]["query"] if r is not e["rows"][0] else None]
        for e in entries for r in e["rows"]]
