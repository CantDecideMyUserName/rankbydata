from tracker.analytics.opps import cannibal as R

from .common import BadInput, api
from .opps import decimal, export_csv, report_json, table_params
from .views import choice, number


def _share(qd):
    return decimal(qd, "share", 10, 1, 50)


def _params(qd):
    return {"share": _share(qd), "mi": number(qd, "mi", 10, 0, 10 ** 9), "level": choice(qd, "level", R.LEVELS, "all"),
            "noise": qd.get("noise") == "1"}


@api(("GET",))
def report(request, domain):
    qd = request.GET
    if "trend" in qd:
        query = qd.get("trend", "")
        if not query.strip():
            raise BadInput("trend needs a query.")
        return report_json(request, domain, "cannibal_trend", R.trend, {"query": query[:300], "share": _share(qd)})
    return report_json(request, domain, "cannibal", R.cannibal, {**_params(qd), **table_params(qd, R.SORTS)})


@api(("GET",))
def export(request, domain):
    qd = request.GET
    t = table_params(qd, R.SORTS)
    return export_csv(request, domain, "cannibal", R.export_rows,
                      {**_params(qd), **{k: t[k] for k in ("sort", "desc", "search")}})
