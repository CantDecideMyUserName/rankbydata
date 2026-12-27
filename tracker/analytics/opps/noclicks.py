from dataclasses import replace

from tracker.analytics.filters import CompiledFilters

from . import benchmark as B
from . import common as C
from . import ctr, plan, rules
from .striking import bounds, merge_data, order, pick_sort, plain, position

DEFAULT_RANGE = (1, B.MAX_POSITION)
DEFAULT_SEEN = rules.MIN_IMPRESSIONS
SORTS = ("label", "impressions", "position")
TABS = ("improve", "normal")
# fewer is chance
LEAST = plan.MIN_EXPECTED
PAGE_ONE = 10
LABELS = {"ctr": "Rewrite title", "striking": "Add an answer", "new": "Write a page", "keep": "Keep title",
          "rank": "Rank higher"}
ON_TOP = "Check the results page first, it may already give the answer."
NAMED = "Answer it under its own heading, and link to the page from related pages."


# filters hide pages that answer
def _site_pages(ctx, tables):
    if not ctx.filters.empty:
        whole = replace(ctx, compare=None, filters=CompiledFilters())
        tables = plan._tables(whole, C.Data(whole))
    queries, pairs = tables
    if not pairs:
        return None
    scale, r = 28 / ctx.range.days, rules.rules(ctx)
    known, _ = plan.split(r, queries, plan._main_pages(queries, pairs), scale)
    return plan.site_pages(r, pairs, known, scale)


def _seen_most(pages):
    return min(pages, key=lambda p: (-pages[p][1], -pages[p][0], p)) if pages else None


def _what(e, page, site, social=False):
    q, pos = e["key"], e["pos"]
    row = {"query": q, "clicks": 0, "impressions": e["agg"][1], "position": pos, "usual": e["exp"], "gain": 0,
           "named": False}
    alone, near = plan.no_page(site, q, pos) if site else (False, None)
    if alone:
        return "new", plan._new_task([{**row, "closest": near or page}], social)["steps"][0]["text"]
    if not e["low"]:
        return ("keep" if B.whole_position(pos) <= ctr.TOP else "rank"), ctr.hint("in_line", pos)
    if pos <= plan.TITLE_POSITION:
        text = plan._step("ctr", [row], "", None)[1]
        return "ctr", f"{text} {ON_TOP}" if B.whole_position(pos) <= ctr.TOP else text
    if page and site and site.names(page, q):
        return "striking", plan._post_text("striking", [row], "", None) if social else NAMED
    return "striking", plan._step("striking", [row], "", None, social)[1]


def _collect(ctx, data, lo, hi, mi, noise=False):
    C.web_only(ctx)
    src = C.need(ctx, "query", data)
    cur, prev = data.keyed(src, ("query",))
    hits = {q: a for q, a in cur.items() if not a[0] and a[1] >= mi and a[3] and lo <= position(a) <= hi}
    pages, site = {}, None
    if hits:
        only = replace(ctx, compare=None)
        near = C.Data(only)
        try:
            tables = _, pairs = plan._tables(only, near)
            pages = {q: _seen_most(pairs[q]) for q in hits if q in pairs}
            site = _site_pages(ctx, tables)
        except C.Unavailable:
            data.warn("Pages per query are not available for these dates.")
        merge_data(data, near)
    bad, hidden = rules.clean(ctx, hits, lambda q: [pages[q]] if pages.get(q) else [], noise)
    brand, out = C.brand_test(ctx) or (lambda q: False), []
    for q, a in hits.items():
        if q in bad:
            continue
        pos = position(a)
        exp = B.expected_ctr(pos, bool(brand(q)))
        missed = None if exp is None else ctr.missed_clicks(0, a[1], exp)
        out.append({"key": q, "agg": a, "pos": pos, "exp": exp, "missed": missed, "low": (missed or 0) >= LEAST})
    return src, out, prev, pages, site, hidden


def _sorted(entries, sort, desc):
    sort, desc = pick_sort(sort, desc, SORTS, "impressions")
    keys = {"label": lambda e: e["key"].lower(), "impressions": lambda e: e["agg"][1], "position": lambda e: e["pos"]}
    return order(entries, sort, desc, keys[sort], lambda e: e["key"], lambda e: e["agg"][1]), sort, desc


def _tabs(entries, search):
    find = (search or "").strip().lower()
    out = {tab: [] for tab in TABS}
    for e in entries:
        if find in e["key"].lower():
            out["improve" if e["low"] else "normal"].append(e)
    return out


def _change(ctx, e, prev):
    if ctx.compare is None:
        return None, None
    before = C.metrics_of((prev or {}).get(e["key"]))
    return before, C.change(e["agg"][1], before["impressions"], "impressions")


def _row(ctx, e, prev, pages, site):
    page = pages.get(e["key"])
    kind, text = _what(e, page, site, bool(ctx.site.platform))
    before, change = _change(ctx, e, prev)
    return {**C.query_info(ctx, e["key"]), "page": {"key": page, "label": C.url_path(page)} if page else None,
            "cur": C.metrics_of(e["agg"]), "prev": before, "change": change, "expected": e["exp"],
            "missed": e["missed"], "status": "improve" if e["low"] else "normal",
            "todo": {"kind": kind, "label": LABELS[kind], "text": text}}


def _summary(entries):
    low = [e for e in entries if e["low"]]
    return {"queries": len(low), "impressions": sum(e["agg"][1] for e in low),
            "page_one": sum(B.whole_position(e["pos"]) <= PAGE_ONE for e in low),
            "missed": sum(e["missed"] for e in low)}


def no_clicks(ctx, pmin=DEFAULT_RANGE[0], pmax=DEFAULT_RANGE[1], mi=DEFAULT_SEEN, tab="improve", sort=None,
              desc=None, search="", page=1, per=100, noise=False):
    lo, hi = bounds(pmin, pmax)
    tab = tab if tab in TABS else TABS[0]

    def fn(data):
        src, entries, prev, pages, site, hidden = _collect(ctx, data, lo, hi, mi, noise)
        tabs = _tabs(entries, search)
        rows, s, d = _sorted(tabs[tab], sort, desc)
        chunk, pg = C.paginate(rows, page, per)
        return src, {
            "params": {"pmin": plain(lo), "pmax": plain(hi), "mi": mi, "tab": tab, "least": LEAST},
            "summary": _summary(entries), "counts": {k: len(v) for k, v in tabs.items()}, "hidden": hidden,
            "sort": s, "dir": "desc" if d else "asc", "pagination": pg,
            "rows": [_row(ctx, e, prev, pages, site) for e in chunk],
        }

    return C.run(ctx, "noclicks", fn)


EXPORT_HEADER = ["Query", "Page", "Impressions", "Impressions change %", "Position", "Usual CTR", "Missed clicks",
                 "What to do", "How"]


def export_rows(ctx, pmin=DEFAULT_RANGE[0], pmax=DEFAULT_RANGE[1], mi=DEFAULT_SEEN, tab="improve", sort=None,
                desc=None, search="", noise=False):
    lo, hi = bounds(pmin, pmax)
    try:
        _, entries, prev, pages, site, _ = _collect(ctx, C.Data(ctx), lo, hi, mi, noise)
    except C.Unavailable:
        return EXPORT_HEADER, []
    rows, _, _ = _sorted(_tabs(entries, search)[tab if tab in TABS else TABS[0]], sort, desc)

    def lines():
        for e in rows:
            page = pages.get(e["key"])
            kind, text = _what(e, page, site, bool(ctx.site.platform))
            _, change = _change(ctx, e, prev)
            yield [e["key"], page, e["agg"][1], change["pct"] if change else None, e["pos"], e["exp"], e["missed"],
                   LABELS[kind], text]

    return EXPORT_HEADER, lines()
