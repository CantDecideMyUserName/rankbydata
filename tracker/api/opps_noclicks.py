from tracker.analytics.opps import noclicks as R

from .common import api
from .opps import decimal, export_csv, report_json, table_params
from .views import choice, number


def _params(qd):
    return {"pmin": decimal(qd, "pmin", R.DEFAULT_RANGE[0], 1, 100),
            "pmax": decimal(qd, "pmax", R.DEFAULT_RANGE[1], 1, 100),
            "mi": number(qd, "mi", R.DEFAULT_SEEN, 0, 10 ** 9), "tab": choice(qd, "tab", R.TABS, R.TABS[0]),
            "noise": qd.get("noise") == "1"}


@api(("GET",))
def report(request, domain):
    qd = request.GET
    return report_json(request, domain, "noclicks", R.no_clicks, {**_params(qd), **table_params(qd, R.SORTS)})


@api(("GET",))
def export(request, domain):
    qd = request.GET
    t = table_params(qd, R.SORTS)
    return export_csv(request, domain, "noclicks", R.export_rows,
                      {**_params(qd), **{k: t[k] for k in ("sort", "desc", "search")}})
