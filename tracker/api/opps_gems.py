from tracker.analytics.opps import gems as R
from tracker.analytics.opps.rules import MIN_IMPRESSIONS

from .common import api
from .opps import decimal, export_csv, report_json, table_params
from .views import number


def _params(qd):
    return {"pmin": decimal(qd, "pmin", R.DEFAULT_RANGE[0], 1, 100),
            "pmax": decimal(qd, "pmax", R.DEFAULT_RANGE[1], 1, 100),
            "mi": number(qd, "mi", MIN_IMPRESSIONS, 0, 10 ** 9), "noise": qd.get("noise") == "1"}


@api(("GET",))
def report(request, domain):
    qd = request.GET
    return report_json(request, domain, "gems", R.gems, {**_params(qd), **table_params(qd, R.SORTS)})


@api(("GET",))
def export(request, domain):
    qd = request.GET
    t = table_params(qd, R.SORTS)
    return export_csv(request, domain, "hidden-gems", R.export_rows,
                      {**_params(qd), **{k: t[k] for k in ("sort", "desc", "search")}})
