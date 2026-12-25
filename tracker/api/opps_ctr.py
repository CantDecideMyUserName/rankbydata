from tracker.analytics.opps import benchmark as B
from tracker.analytics.opps import ctr as R

from .common import api
from .opps import export_csv, report_json, table_params
from .views import choice, number

BRAND = ("exclude", "include")


def _params(qd):
    return {
        "pmin": number(qd, "pmin", 1, 1, B.MAX_POSITION), "pmax": number(qd, "pmax", 10, 1, B.MAX_POSITION),
        "mi": number(qd, "mi", 20, 0, 10 ** 9), "tab": choice(qd, "tab", R.TABS, "all"),
        "dim": choice(qd, "dim", R.DIMS, "queries"),
        "include_branded": choice(qd, "brand", BRAND, "exclude") == "include", "noise": qd.get("noise") == "1",
    }


@api(("GET",))
def report(request, domain):
    return report_json(request, domain, "ctr", R.ctr_report,
                       {**_params(request.GET), **table_params(request.GET, R.SORTS)})


@api(("GET",))
def export(request, domain):
    t = table_params(request.GET, R.SORTS)
    kwargs = {**_params(request.GET), "sort": t["sort"], "desc": t["desc"], "search": t["search"]}
    return export_csv(request, domain, "ctr", R.export_rows, kwargs)
