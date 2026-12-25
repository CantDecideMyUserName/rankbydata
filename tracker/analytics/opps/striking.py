from dataclasses import replace

from . import common as C
from . import rules
DEFAULT_RANGE = (3, 10)
SORTS = ("label", "clicks", "impressions", "ctr", "position", "change", "pages")
ASC = ("label", "position")
PAGES_SHOWN = 10


def bounds(pmin, pmax):
    lo, hi = sorted((round(float(pmin), 1), round(float(pmax), 1)))
    return lo, hi


def plain(v):
    return int(v) if float(v).is_integer() else v


def position(agg):
    return round(agg[2] / agg[3], 1) if agg and agg[3] else None


def pair_source(ctx, data):
    # country and device need live
    if ctx.filters.levels & {"country", "device"}:
        return "live"
    return data.cover("query_page_day")


def cur_only(ctx):
    return C.Data(replace(ctx, compare=None))


def merge_data(into, other):
    for w in other.warnings:
        into.warn(w)
    into.live = into.live or other.live


def top_queries(ctx, store):
    brand = C.brand_test(ctx)
    best = {}
    for (q, p), a in store.items():
        if brand is not None and brand(q):
            continue
        k = (a[0], a[1])
        have = best.get(p)
        if have is None or k > have[0] or (k == have[0] and q < have[1]):
            best[p] = (k, q)
    return {p: q for p, (_, q) in best.items()}


def _without_query_filters(ctx):
    f = ctx.filters
    if f.query is None and not (f.positions or f.position):
        return None
    loose = replace(f, query=None, position=None, positions=(), levels=f.levels - {"query"},
                    gsc=[g for g in f.gsc if g.get("dimension") != "query"],
                    live_dims=f.live_dims - {"query", "date"})
    return replace(ctx, compare=None, filters=loose)


# top query ignores query filters
def page_tops(ctx, data, store):
    loose = _without_query_filters(ctx)
    if loose is None:
        return top_queries(ctx, store)
    other = C.Data(loose)
    try:
        full, _ = other.keyed(pair_source(loose, other), ("query", "page"))
    except C.Unavailable:
        return top_queries(ctx, store)
    finally:
        merge_data(data, other)
    return top_queries(ctx, full)


def by_query(store, wanted=None):
    out = {}
    for (q, p), a in store.items():
        if wanted is not None and q not in wanted:
            continue
        out.setdefault(q, []).append((p, a))
    for pages in out.values():
        pages.sort(key=lambda x: (-x[1][0], -x[1][1], x[0]))
    return out


def order(entries, sort, desc, keyf, label, size):
    entries.sort(key=lambda e: label(e).lower())
    entries.sort(key=lambda e: -size(e))
    keyed = [(keyf(e), e) for e in entries]
    have = [x for x in keyed if x[0] is not None]
    have.sort(key=lambda x: x[0], reverse=desc)
    return [e for _, e in have] + [e for v, e in keyed if v is None]


def pick_sort(sort, desc, sorts, default):
    sort = sort if sort in sorts else default
    if desc is None:
        desc = sort not in ASC
    return sort, desc


def _collect(ctx, data, lo, hi, noise=False):
    C.web_only(ctx)
    src = C.need(ctx, "query", data)
    cur, prev = data.keyed(src, ("query",))
    hits = {q: a for q, a in cur.items() if a[3] and lo <= position(a) <= hi}
    pages, tops = {}, {}
    if hits:
        only = cur_only(ctx)
        try:
            store, _ = only.keyed(pair_source(ctx, only), ("query", "page"))
        except C.Unavailable:
            data.warn("Pages per query are not available for these dates.")
        else:
            pages = by_query(store, hits)
            tops = page_tops(ctx, only, store)
        merge_data(data, only)
    bad, hidden = rules.clean(ctx, hits, lambda q: [p for p, _ in pages.get(q, ())[:3]], noise)
    return src, {q: a for q, a in hits.items() if q not in bad}, prev, pages, tops, hidden


def _change(ctx, cur, prev):
    if ctx.compare is None:
        return None
    return C.change(cur[0], (prev or (0, 0, 0.0, 0))[0], "clicks")


def _entries(ctx, hits, prev, pages, sort, desc, search):
    rows = []
    for q, a in hits.items():
        p = prev.get(q) if prev is not None else None
        rows.append((q, a, p, len(pages.get(q, ()))))
    if search:
        s = search.lower()
        rows = [r for r in rows if s in r[0].lower()]
    sort, desc = pick_sort(sort, desc, SORTS, "impressions")
    prop = "pct" if ctx.state.change == "pct" else "abs"
    keys = {
        "label": lambda e: e[0].lower(),
        "clicks": lambda e: e[1][0],
        "impressions": lambda e: e[1][1],
        "ctr": lambda e: C.val(e[1], "ctr"),
        "position": lambda e: position(e[1]),
        "change": lambda e: (_change(ctx, e[1], e[2]) or {}).get(prop),
        "pages": lambda e: e[3],
    }
    rows = order(rows, sort, desc, keys[sort], lambda e: e[0], lambda e: e[1][1])
    return rows, sort, desc


def _page_row(ctx, q, p, a, tops):
    top = tops.get(p)
    return {**C.page_info(ctx, p), "cur": C.metrics_of(a), "top_query": top, "top_is_this": top == q}


def _row(ctx, entry, pages, tops):
    q, a, p, n = entry
    row = C.query_info(ctx, q)
    row["cur"] = C.metrics_of(a)
    if ctx.compare is None:
        row["prev"] = row["change"] = None
    else:
        row["prev"] = C.metrics_of(p)
        row["change"] = _change(ctx, a, p)
    shown = pages.get(q, [])[:PAGES_SHOWN]
    row["page_count"] = n
    row["pages"] = [_page_row(ctx, q, pg, pa, tops) for pg, pa in shown]
    row["more_pages"] = max(0, n - len(shown))
    return row


def striking(ctx, pmin=3, pmax=10, sort=None, desc=None, search="", page=1, per=100, noise=False):
    lo, hi = bounds(pmin, pmax)
    search = (search or "").strip()

    def fn(data):
        src, hits, prev, pages, tops, hidden = _collect(ctx, data, lo, hi, noise)
        rows, s, d = _entries(ctx, hits, prev, pages, sort, desc, search)
        chunk, pg = C.paginate(rows, page, per)
        return src, {
            "params": {"pmin": plain(lo), "pmax": plain(hi)},
            "brand_set": C.brand_test(ctx) is not None,
            "totals": {"queries": len(rows), "clicks": sum(r[1][0] for r in rows),
                       "impressions": sum(r[1][1] for r in rows)},
            "hidden": hidden, "sort": s, "dir": "desc" if d else "asc",
            "pagination": pg,
            "rows": [_row(ctx, e, pages, tops) for e in chunk],
        }

    return C.run(ctx, "striking", fn)


EXPORT_HEADER = ["Query", "Clicks", "Impressions", "CTR", "Position", "Clicks change %", "Pages", "Top page",
                 "Top page's top query"]


def export_rows(ctx, pmin=3, pmax=10, sort=None, desc=None, search="", noise=False):
    lo, hi = bounds(pmin, pmax)
    data = C.Data(ctx)
    try:
        _, hits, prev, pages, tops, _ = _collect(ctx, data, lo, hi, noise)
    except C.Unavailable:
        return EXPORT_HEADER, []
    rows, _, _ = _entries(ctx, hits, prev, pages, sort, desc, (search or "").strip())

    def lines():
        for q, a, p, n in rows:
            m = C.metrics_of(a)
            chg = _change(ctx, a, p)
            first = pages.get(q)
            top = first[0][0] if first else None
            yield [q, m["clicks"], m["impressions"], m["ctr"], m["position"], chg["pct"] if chg else None, n,
                   top, tops.get(top) if top else None]

    return EXPORT_HEADER, lines()
