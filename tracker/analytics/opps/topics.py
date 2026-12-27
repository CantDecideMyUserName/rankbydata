from collections import defaultdict
from dataclasses import replace

from tracker import profiles
from tracker.analytics import sections as S
from tracker.analytics.data import add_into
from tracker.analytics.filters import rule_predicate
from tracker.analytics.state import parse_filter

from . import common as C
from . import plan
from . import rules as R
from . import topic_pick as P
from . import words as W

# impressions in 28 days
GAP_SEEN = 40
PAGES, GAPS, INSIDE = 12, 8, 20
KNOWN = 0.6
EXTRA = 2
KINDS = {"topics": ("query", "Topic"), "sections": ("page", "Section")}


def _tests(ctx, data, kind):
    topics = kind == "topics"
    objs = S._clusters(ctx) if topics else S._groups(ctx)
    return [(o.id, qp, pp) for o, qp, pp in S._compiled(ctx, objs, data.warnings, KINDS[kind][1])]


def _hit(test, q, p):
    _, qp, pp = test
    return (qp is None or qp(q)) and (pp is None or pp(p))


# rules on the list's own column
def _plain(tests, kind):
    own, other = (1, 2) if kind == "topics" else (2, 1)
    return [(t[0], t[own]) for t in tests if t[other] is None], [t for t in tests if t[other] is not None]


def _page(p):
    return {"key": p, "label": C.url_path(p)} if p else None


def _sum(rows, keep=lambda key: True):
    store = {}
    for key, a in (rows or {}).items():
        if keep(key):
            add_into(store, 1, *a)
    return S.metrics_of(store.get(1))


def _pages(pairs, whole=None):
    store, best, count = {}, {}, defaultdict(int)
    for q, p, a in pairs:
        add_into(store, p, *a)
        count[p] += 1
        best[p] = max(best.get(p, (-1, -1, "")), (a[1], a[0], q))
    if whole is not None:
        store = whole
    out = [{**_page(p), **S.metrics_of(a), "queries": count[p], "top_query": best[p][2] if p in best else None}
           for p, a in store.items()]
    return sorted(out, key=lambda r: (-r["clicks"], -r["impressions"], r["key"]))


def _last_words(url):
    return {W.stem(w) for w in W.words(C.url_path(url).split("?")[0].rstrip("/").split("/")[-1]) if w not in W.STOP}


# named after the topic, else seen most
def _main(pages, name=""):
    if not pages:
        return None
    want = {W.stem(w) for w in W.words(name) if w not in W.STOP}
    extra = {r["key"]: len(ws - want - P.TOOLS) for r in pages if want and want <= (ws := _last_words(r["key"]))}
    least = min(extra.values(), default=9)
    fits = [r for r in pages if extra.get(r["key"]) == least] if least <= EXTRA else pages
    return max(fits, key=lambda r: (r["impressions"], r["clicks"], r["key"]))["key"]


def _series(ctx, data, source, tests, kind):
    level = KINDS[kind][0]
    plain, mixed = _plain(tests, kind)
    days, known = defaultdict(dict), {}
    # the chart has no comparison
    now = C.Data(replace(ctx, compare=None))
    read = lambda src, dims: (data if src == "live" else now).stream(src, dims)  # noqa: E731
    for d, k, *a in read(source, (level,)) if plain else ():
        ids = known.get(k)
        if ids is None:
            ids = known[k] = [i for i, test in plain if test(k)]
        for i in ids:
            add_into(days[i], d, *a)
    if mixed:
        for d, k, *a in read(plan.pair_source(ctx, data), ("query", "page")):
            for t in mixed:
                if _hit(t, *k):
                    add_into(days[t[0]], d, *a)
    dates = data.data_dates() if tests else set()
    return {t[0]: S._series(S._bucket_aggs(days[t[0]], dates, ctx.buckets)) for t in tests}


def _gaps(rules, queries, pairs, scale):
    known, _ = plan.split(rules, queries, plan._main_pages(queries, pairs), scale)
    pages, wide = plan.site_pages(rules, pairs, known, scale), []
    for q, c, i, pos, page in known:
        if pos > 10.5:
            cover, near = pages.closest(q)
            if cover < plan.GAP_COVER and not pages.misspelt(q):
                wide.append({"query": q, "clicks": c, "impressions": i, "position": round(pos, 1),
                             "page": near or page})
    out = []
    for rows in plan.alike_groups(rules, wide):
        total = plan._totals(rows)
        if total["impressions"] * scale >= GAP_SEEN:
            out.append({"query": rows[0]["query"], **total, "count": len(rows), "closest": _page(rows[0]["page"]),
                        "queries": [{k: v for k, v in r.items() if k != "page"} for r in rows[:INSIDE]]})
    return sorted(out, key=lambda g: (-g["impressions"], g["query"]))


def _suggested(ctx, rules, queries, before, pairs, plain):
    rows = [(q, a[0], a[1]) for q, a in queries.items() if not rules.reason(q)]
    pages = {p for ps in pairs.values() for p in ps}
    names, out = {o.name.lower() for o in S._clusters(ctx)}, []
    for s in P.pick(profiles.brand_host(ctx.site), rows, pages):
        rule = P.rule_of(s["values"], queries)
        test = rule_predicate(**rule[0])
        hits = {q: a for q, a in queries.items() if test(q)}
        have = sum(a[1] for q, a in hits.items() if any(mine(q) for _, mine in plain))
        if s["name"].lower() in names or have > KNOWN * max(sum(a[1] for a in hits.values()), 1):
            continue
        found = _pages((q, p, a) for q in hits for p, a in pairs.get(q, {}).items())
        out.append({"name": s["name"], "rules": rule, "queries": len(hits), "cur": _sum(hits),
                    "prev": _sum(before, test) if before is not None else None,
                    "examples": sorted(hits, key=lambda q: (-hits[q][1], q))[:4],
                    "page_count": len(found), "main": _page(_main(found, s["name"]))})
    return sorted(out, key=lambda s: (-s["cur"]["impressions"], s["name"]))


def _items(ctx, data, kind):
    try:
        spec = S.spec_clusters(ctx, data) if kind == "topics" else S.spec_groups(ctx, data)
    except C.Unavailable as e:
        if e.code != "no_clusters":
            raise
        return [], False
    rows = [{**spec.make(key), "cur": S.metrics_of(cur),
             "prev": S.metrics_of(prev) if ctx.compare is not None else None} for key, cur, prev in spec.items]
    return rows, bool(spec.extra.get("auto"))


def board(ctx, kind="topics"):
    topics, level = kind == "topics", KINDS[kind][0]

    def fn(data):
        C.web_only(ctx)
        source = C.need(ctx, level, data)
        items, auto = _items(ctx, data, kind)
        tests = _tests(ctx, data, kind)
        if auto:
            # folders stand in for sections
            for n, row in enumerate(items):
                f = parse_filter(row["filter"])
                row["id"] = f"auto{n}"
                tests.append((row["id"], None, rule_predicate("page", f.op, f.value)))
        whole, before = data.keyed(source, (level,))
        raw, _ = data.keyed(plan.pair_source(ctx, data), ("query", "page"))
        pairs = plan.page_pairs(raw)
        plain, mixed = _plain(tests, kind)
        held = defaultdict(list)
        for (q, p), a in raw.items():
            for t in tests:
                if _hit(t, q, p):
                    held[t[0]].append((q, W.page_url(p) if topics else p, a))
        inside = {k for k in {**whole, **(before or {})} if any(test(k) for _, test in plain)}
        inside |= {x[0 if topics else 1] for t in mixed for x in held[t[0]]}
        scale, gaps = 28 / ctx.range.days, []
        if topics:
            rules = R.rules(ctx)
            gaps = _gaps(rules, whole, pairs, scale)
        for g in gaps:
            g["topics"] = [i for i, test in plain if any(test(r["query"]) for r in g["queries"])]
        series = _series(ctx, data, source, tests, kind)
        own = {o.id: o for o in (S._clusters(ctx) if topics else S._groups(ctx))}
        for row in items:
            i = row["id"]
            rule = next((test for j, test in plain if j == i), None)
            pages = _pages(held[i], None if topics or rule is None else {p: a for p, a in whole.items() if rule(p)})
            mine = [g for g in gaps if i in g["topics"]]
            row["name"] = "No folder" if auto and row["label"] == "/" else row["label"]
            row.update(rules=None if auto else own[i].rules, main=_main(pages, row["name"]) if topics else (pages[0]["key"] if pages else None),
                       page_count=len(pages), pages=pages[:PAGES], gap_count=len(mine), gaps=mine[:GAPS],
                       queries=len({q for q, _, _ in held[i]}), series=series.get(i))
        out = {"kind": kind, "auto": auto, "items": items, "gaps": gaps,
               "suggested": _suggested(ctx, rules, whole, before, pairs, plain) if topics else [],
               "buckets": [{"start": S._iso(b.start), "end": S._iso(b.end), "partial": b.partial}
                           for b in ctx.buckets]}
        for name, keep in (("total", lambda k: True), ("inside", lambda k: k in inside),
                           ("outside", lambda k: k not in inside)):
            out[name] = {"cur": _sum(whole, keep), "prev": _sum(before, keep) if before is not None else None,
                         "count": sum(keep(k) for k in whole)}
        return source, out

    return C.run(ctx, "topics", fn)


ORDERS = {"clicks": lambda x: (-x[1][0], -x[1][1], x[0]), "impressions": lambda x: (-x[1][1], -x[1][0], x[0])}


# queries or pages in no topic
def outside(ctx, kind="topics", search="", sort="impressions", every=False, page=1, per=25):
    topics, level = kind == "topics", KINDS[kind][0]

    def fn(data):
        C.web_only(ctx)
        source = C.need(ctx, level, data)
        plain, mixed = _plain(_tests(ctx, data, kind), kind)
        cur, prev = data.keyed(source, (level,))
        held = set()
        if mixed:
            raw, _ = data.keyed(plan.pair_source(ctx, data), ("query", "page"))
            held = {k[0 if topics else 1] for k in raw if any(_hit(t, *k) for t in mixed)}
        rules, find = R.rules(ctx), W.plain(search)
        rows, hidden = [], []
        for k, a in cur.items():
            if k in held or any(test(k) for _, test in plain):
                continue
            why = None if every or not topics else rules.reason(k)
            if why:
                hidden.append(why)
            elif find in W.plain(k):
                rows.append((k, a))
        rows.sort(key=ORDERS[sort])
        chunk, pages = C.paginate(rows, page, per)
        info = C.query_info if topics else C.page_info
        return source, {"kind": kind, "sort": sort, "pagination": pages, "hidden": len(hidden), "rows": [
            {**info(ctx, k), **S.metrics_of(a),
             "prev": S.metrics_of(prev.get(k)) if prev is not None else None} for k, a in chunk]}

    return C.run(ctx, "outside", fn)
