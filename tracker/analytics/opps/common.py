from tracker.analytics import sections as S
from tracker.analytics.data import EXTRA, MAX_ROWS, Data, Unavailable
from tracker.analytics.dates import short_date
from tracker.analytics.filters import brand_key, brand_predicate, quiet, url_path
from tracker.analytics.membership import cached_pred
from tracker.analytics.rx import SlowRegex

ACTION_KINDS = ("striking", "cannibal", "decay", "ctr", "lowvalue")

val = S.val
metrics_of = S.metrics_of
change = S.change
serp = S.serp
priority_query = S.priority_query
priority_page = S.priority_page
tracked_set = S.tracked_set

__all__ = ["ACTION_KINDS", "MAX_ROWS", "Data", "Unavailable", "brand_test", "change", "metrics_of",
           "need", "page_info", "stored", "priority_page", "priority_query", "query_info", "run", "serp", "tracked_set",
           "url_path", "val", "web_only", "paginate"]


def run(ctx, report, fn, code_messages=None):
    out = S._run(ctx, report, fn, code_messages)
    out["report"] = out.pop("section")
    return out


def need(ctx, level, data):
    return S._need(ctx, level, data)


def web_only(ctx):
    S._web_only(ctx)


def brand_test(ctx):
    if "opps_brand" not in ctx.memo:
        try:
            ctx.memo["opps_brand"] = quiet(cached_pred(ctx.site, "query", brand_key(ctx.site),
                                                       brand_predicate(ctx.site), ctx.through, ctx.memo))
        except SlowRegex:
            # reports still work without it
            ctx.memo["opps_brand"] = None
            ctx.warnings.append(S.MESSAGES["slow_brand"])
    return ctx.memo["opps_brand"]


def query_info(ctx, q):
    brand = brand_test(ctx)
    return {"key": q, "label": q, "filter": f"query:equals:{q}", "serp": serp(q),
            "priority": priority_query(ctx)(q), "tracked": q in tracked_set(ctx),
            "branded": bool(brand and brand(q))}


def page_info(ctx, p):
    return {"key": p, "label": url_path(p), "url": p, "filter": f"page:equals:{p}",
            "priority": priority_page(ctx)(p)}


def paginate(rows, page=1, per=100):
    per = max(1, min(500, per))
    pages = max(1, -(-len(rows) // per))
    page = max(1, min(page, pages))
    return rows[(page - 1) * per:page * per], {"page": page, "per": per, "pages": pages, "total": len(rows)}


# stored rows only, never live
def stored(data, source, start, end):
    first, _ = data._core_bounds()
    if first is not None and first > start:
        data.warn(f"Data starts on {short_date(first)}.")
    if source not in EXTRA:
        return source
    lo, hi = data._bounds(source)
    if lo is None:
        raise Unavailable("not_synced")
    if lo > start and (first is None or lo > first):
        data.warn(f"{EXTRA[source]} data starts on {short_date(lo)}.")
    if hi < end:
        data.warn(f"{EXTRA[source]} data ends on {short_date(hi)}.")
    return source
