from datetime import date

from tracker.analytics.opps import decay as R

from . import engine
from .common import BadInput, api, state_errors
from .opps import build, csv_response, decimal, report_json, table_params
from .views import choice, number

MONTHS = tuple(str(m) for m in R.HEAT_MONTHS)
BIG = 10 ** 9


def _mc(qd):
    return number(qd, "mc", 10, 0, BIG)


def _table(qd):
    return {"mc": _mc(qd), "status": choice(qd, "status", R.STATUSES, "all"), **table_params(qd, R.SORTS, per=50)}


def _heat(qd):
    ht = decimal(qd, "ht", None, 1, BIG)
    return {"metric": choice(qd, "hm", R.HEAT_METRICS, "clicks"), "months": int(choice(qd, "hn", MONTHS, "16")),
            "grain": choice(qd, "hg", R.HEAT_GRAINS, "month"), "threshold": ht,
            "search": qd.get("hs", "").strip()[:300], "page": number(qd, "hp", 1, 1, 10 ** 6),
            "per": number(qd, "per", 50, 1, 500), "mc": _mc(qd)}


def _date(qd, key):
    try:
        return date.fromisoformat(qd.get(key, ""))
    except ValueError:
        raise BadInput(f"{key} must be a date.")


def _queries(qd):
    url = qd.get("url", "").strip()
    if not url:
        raise BadInput("url is required.")
    vs = choice(qd, "vs", R.VS, "2mo")
    cell = None
    if vs == "cell":
        cell = (_date(qd, "cs"), _date(qd, "ce"))
        if cell[0] > cell[1]:
            raise BadInput("cs must be on or before ce.")
    return {"url": url, "vs": vs, "cell": cell, "limit": number(qd, "limit", 50, 1, 500)}


@api(("GET",))
def table(request, domain):
    return report_json(request, domain, "decay", R.decaying_pages, _table(request.GET))


@api(("GET",))
def heatmap(request, domain):
    return report_json(request, domain, "decay_heatmap", R.heatmap, _heat(request.GET))


@api(("GET",))
def queries(request, domain):
    return report_json(request, domain, "decay_queries", R.page_queries, _queries(request.GET))


@api(("GET",))
def export(request, domain):
    qd = request.GET
    part = choice(qd, "part", ("table", "heatmap"), "table")
    kwargs = _heat(qd) if part == "heatmap" else _table(qd)
    ctx = build(request, domain)
    with state_errors(engine.load("google")):
        header, rows = R.export_rows(ctx, part, **kwargs)
    resp = csv_response(ctx, f"decay-{part}", header, rows)
    resp["Content-Disposition"] = f'attachment; filename="{ctx.site.file_name}-decay-{part}-{ctx.through}.csv"'
    return resp
