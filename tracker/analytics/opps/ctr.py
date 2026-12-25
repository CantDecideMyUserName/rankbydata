import math
from dataclasses import replace

from . import benchmark as B
from . import common as C
from . import rules

SORTS = ("label", "clicks", "impressions", "ctr", "position", "expected", "diff", "missed")
TABS = ("all", "below", "above")
DIMS = ("queries", "pages")
TOLERANCE = 0.2
ASC = ("label", "position")
POINTS = 1500
TOP = 3
STATUS_LABELS = {"above": "Above", "below": "Below", "in_line": "In line"}

HINTS = {
    ("below", "top"): "Ranks well but gets few clicks. Rewrite the title and meta description.",
    ("below", "first"): "Fewer clicks than usual for this spot. Test a clearer title and description.",
    ("below", "deep"): "Few clicks this far down. Work on ranking higher first.",
    ("in_line", "top"): "Normal for the top 3. Keep the title.",
    ("in_line", "first"): "Normal for this spot. Rank higher to get more clicks.",
    ("in_line", "deep"): "Normal for this spot. Rank higher to get more clicks.",
    ("above", "top"): "Beats the benchmark. Keep the title.",
    ("above", "first"): "The title works. Rank higher to get more clicks.",
    ("above", "deep"): "The title works. Rank higher to get more clicks.",
}


def whole(x):
    return int(math.floor(x + 0.5))


def status_of(ctr, expected):
    ratio = round(ctr / expected, 6)
    if ratio > 1 + TOLERANCE:
        return "above"
    if ratio < 1 - TOLERANCE:
        return "below"
    return "in_line"


def missed_clicks(clicks, impressions, expected):
    return max(0, whole(expected * impressions - clicks))


def hint(status, position):
    n = B.whole_position(position)
    band = "top" if n <= TOP else "first" if n <= 10 else "deep"
    return HINTS[(status, band)]


def bounds(pmin, pmax):
    lo, hi = sorted((int(pmin), int(pmax)))
    return max(1, lo), min(B.MAX_POSITION, hi)


def _fold(store, keep):
    out = {}
    for (q, p), a in store.items():
        if not keep(q):
            continue
        b = out.get(p)
        if b is None:
            out[p] = list(a)
        else:
            for k in range(4):
                b[k] += a[k]
    return out


def _best(store, key_of, other_of, keep=None):
    best = {}
    for pair, a in store.items():
        if keep is not None and not keep(pair):
            continue
        k, o = key_of(pair), other_of(pair)
        rank = (a[0], a[1])
        have = best.get(k)
        if have is None or rank > have[0] or (rank == have[0] and o < have[1]):
            best[k] = (rank, o)
    return {k: o for k, (_, o) in best.items()}


def _pairs(ctx, data):
    only = C.Data(replace(ctx, compare=None))
    try:
        src = "live" if ctx.filters.levels & {"country", "device"} else only.cover("query_page_day")
        store, _ = only.keyed(src, ("query", "page"))
    except C.Unavailable:
        store = None
    for w in only.warnings:
        data.warn(w)
    data.live = data.live or only.live
    return store


class Found:
    def __init__(self, src, entries, prev, brand, drop, chip, basis, band=None):
        self.src, self.entries, self.prev = src, entries, prev
        self.brand, self.drop, self.chip, self.basis = brand, drop, chip, basis
        self.band = entries if band is None else band
        self.tops, self.hidden = {}, rules.reasons(())


def _collect(ctx, data, dim, lo, hi, mi, include_branded, noise=False):
    C.web_only(ctx)
    brand = C.brand_test(ctx)
    chip = any(f.dim == "brand" for f in ctx.state.filters)
    drop = brand is not None and not include_branded and not chip
    is_branded = (lambda q: bool(brand(q))) if brand is not None else (lambda q: False)
    store = None
    if dim == "pages":
        src = C.need(ctx, "page", data)
        if drop and src == "page_day":
            src = data.cover("query_page_day")
        if drop:
            store, pstore = data.keyed(src, ("query", "page"))

            def keep(q):
                return not is_branded(q)

            cur, prev = _fold(store, keep), (_fold(pstore, keep) if pstore is not None else None)
        else:
            cur, prev = data.keyed(src, ("page",))
        basis = "non_branded" if drop else "all"
    else:
        src = C.need(ctx, "query", data)
        cur, prev = data.keyed(src, ("query",))
        basis = "non_branded" if brand is not None and not chip else "all"
    band = []
    for key, a in cur.items():
        c, i, pw, pi = a
        if not pi or i < mi:
            continue
        pos = round(pw / pi, 1)
        # curve points use rounded position
        if not lo <= B.whole_position(pos) <= hi:
            continue
        branded = dim == "queries" and is_branded(key)
        if branded and drop:
            continue
        exp = B.expected_ctr(pos, branded)
        if exp is None:
            continue
        ctr = c / i
        band.append({"key": key, "agg": a, "pos": pos, "ctr": ctr, "exp": exp, "branded": branded,
                     "status": status_of(ctr, exp), "missed": missed_clicks(c, i, exp), "diff": ctr - exp})
    hidden = None
    if dim == "queries":
        # brand has its own switch
        store = _pairs(ctx, data) if band else None
        tops = _best(store, lambda qp: qp[0], lambda qp: qp[1]) if store else {}
        bad, hidden = rules.clean(ctx, [e["key"] for e in band], lambda q: [tops[q]] if q in tops else [], noise,
                                  () if drop else ("own",))
        band = [e for e in band if e["key"] not in bad]
    entries = [e for e in band if lo <= e["pos"] <= hi]
    found = Found(src, entries, prev, brand, drop, chip, basis, band)
    found.hidden = hidden or found.hidden
    if entries:
        if store is None:
            store = _pairs(ctx, data)
        if store is None:
            data.warn("Top pages are not available for these dates." if dim == "queries"
                      else "Top queries are not available for these dates.")
        elif dim == "queries":
            found.tops = _best(store, lambda qp: qp[0], lambda qp: qp[1])
        else:
            # top non-branded query
            found.tops = _best(store, lambda qp: qp[1], lambda qp: qp[0], lambda qp: not is_branded(qp[0]))
    return found


def _curve(found, lo, hi):
    out = []
    use = [e for e in found.band if not (found.basis == "non_branded" and e["branded"])]
    for n in range(lo, hi + 1):
        hits = [e for e in use if B.whole_position(e["pos"]) == n]
        c = sum(e["agg"][0] for e in hits)
        i = sum(e["agg"][1] for e in hits)
        out.append({"position": n, "expected": B.CTR[n], "expected_branded": B.CTR_BRANDED[n],
                    "ctr": round(c / i, 4) if i else None, "queries": len(hits), "clicks": c, "impressions": i})
    return out


def _searched(entries, search, dim):
    if not search:
        return entries
    s = search.lower()
    if dim == "pages":
        return [e for e in entries if s in C.url_path(e["key"]).lower()]
    return [e for e in entries if s in e["key"].lower()]


def _sorted(entries, tab, sort, desc, dim):
    if sort not in SORTS:
        sort = "diff" if tab == "above" else "missed"
    if desc is None:
        desc = sort not in ASC
    label = (lambda e: C.url_path(e["key"]).lower()) if dim == "pages" else (lambda e: e["key"].lower())
    keys = {
        "label": label,
        "clicks": lambda e: e["agg"][0],
        "impressions": lambda e: e["agg"][1],
        "ctr": lambda e: e["ctr"],
        "position": lambda e: e["pos"],
        "expected": lambda e: e["exp"],
        "diff": lambda e: e["diff"],
        "missed": lambda e: e["missed"],
    }
    out = sorted(entries, key=label)
    out.sort(key=lambda e: -e["agg"][1])
    out.sort(key=keys[sort], reverse=desc)
    return out, sort, desc


def _tabbed(entries, tab):
    if tab == "all":
        return entries
    return [e for e in entries if e["status"] == tab]


def _link(key):
    return {"key": key, "label": C.url_path(key)} if key else None


def _row(ctx, found, e, dim):
    key, a = e["key"], e["agg"]
    if dim == "pages":
        row = C.page_info(ctx, key)
        row["branded"] = False
        top = found.tops.get(key)
        row["query"] = {"key": top, "label": top} if top else None
    else:
        row = C.query_info(ctx, key)
        row["page"] = _link(found.tops.get(key))
    row["cur"] = C.metrics_of(a)
    if ctx.compare is None:
        row["prev"] = row["change"] = None
    else:
        p = found.prev.get(key) if found.prev is not None else None
        row["prev"] = C.metrics_of(p)
        row["change"] = C.change(row["cur"]["ctr"], row["prev"]["ctr"], "ctr")
    row.update({
        "expected": e["exp"], "diff": round(e["diff"], 4), "ratio": round(e["ctr"] / e["exp"], 2),
        "status": e["status"], "missed": e["missed"], "hint": hint(e["status"], e["pos"]),
    })
    return row


def _points(entries, dim):
    top = sorted(entries, key=lambda e: (-e["agg"][1], e["key"]))[:POINTS]
    label = C.url_path if dim == "pages" else (lambda k: k)
    return [[e["pos"], round(e["ctr"], 4), e["agg"][1], e["status"], label(e["key"]), e["branded"]] for e in top]


def _bench_info():
    return {**B.SOURCE, "max_position": B.MAX_POSITION,
            "curve": [[n, v] for n, v in sorted(B.CTR.items())],
            "branded_curve": [[n, v] for n, v in sorted(B.CTR_BRANDED.items())]}


def _summary(entries):
    out = {"rows": len(entries), "below": 0, "above": 0, "in_line": 0, "missed": 0, "clicks": 0, "impressions": 0}
    for e in entries:
        out[e["status"]] += 1
        out["missed"] += e["missed"]
        out["clicks"] += e["agg"][0]
        out["impressions"] += e["agg"][1]
    return out


def ctr_report(ctx, pmax=10, mi=20, tab="all", sort=None, desc=None, search="", page=1, per=100, pmin=1,
               dim="queries", include_branded=False, noise=False):
    lo, hi = bounds(pmin, pmax)
    tab = tab if tab in TABS else "all"
    dim = dim if dim in DIMS else "queries"
    search = (search or "").strip()

    def fn(data):
        found = _collect(ctx, data, dim, lo, hi, mi, include_branded, noise)
        shown = _searched(found.entries, search, dim)
        counts = {"all": len(shown), "below": 0, "above": 0}
        for e in shown:
            if e["status"] in counts:
                counts[e["status"]] += 1
        rows, s, d = _sorted(_tabbed(shown, tab), tab, sort, desc, dim)
        chunk, pg = C.paginate(rows, page, per)
        return found.src, {
            "benchmark": _bench_info(),
            "params": {"pmin": lo, "pmax": hi, "mi": mi, "tab": tab, "dim": dim,
                       "brand": "include" if include_branded else "exclude"},
            "brand": {"set": found.brand is not None, "exclude": found.drop, "filter": found.chip},
            "basis": found.basis,
            "curve": _curve(found, lo, hi),
            "points": _points(found.entries, dim),
            "summary": _summary(found.entries),
            "counts": counts, "hidden": found.hidden,
            "sort": s, "dir": "desc" if d else "asc",
            "pagination": pg,
            "rows": [_row(ctx, found, e, dim) for e in chunk],
        }

    return C.run(ctx, "ctr", fn)


def export_rows(ctx, pmax=10, mi=20, tab="all", sort=None, desc=None, search="", pmin=1, dim="queries",
                include_branded=False, noise=False):
    lo, hi = bounds(pmin, pmax)
    dim = dim if dim in DIMS else "queries"
    pages = dim == "pages"
    header = ["Page" if pages else "Query", "Clicks", "Impressions", "CTR", "Position", "Expected CTR",
              "Difference (points)", "Status", "Missed clicks", "Top query" if pages else "Top page", "Hint"]
    data = C.Data(ctx)
    try:
        found = _collect(ctx, data, dim, lo, hi, mi, include_branded, noise)
    except C.Unavailable:
        return header, []
    tab = tab if tab in TABS else "all"
    rows, _, _ = _sorted(_tabbed(_searched(found.entries, (search or "").strip(), dim), tab), tab, sort, desc, dim)

    def lines():
        for e in rows:
            c, i = e["agg"][0], e["agg"][1]
            top = found.tops.get(e["key"])
            yield [e["key"], c, i, c / i, e["pos"], e["exp"], f"{e['diff'] * 100:.2f}", STATUS_LABELS[e["status"]],
                   e["missed"], top, hint(e["status"], e["pos"])]

    return header, lines()
