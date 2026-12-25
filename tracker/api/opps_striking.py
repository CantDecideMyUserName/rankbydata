from tracker.analytics.opps import striking as R

from .common import api
from .opps import decimal, export_csv, report_json, table_params


def _params(qd):
    return {"pmin": decimal(qd, "pmin", R.DEFAULT_RANGE[0], 1, 100),
            "pmax": decimal(qd, "pmax", R.DEFAULT_RANGE[1], 1, 100), "noise": qd.get("noise") == "1"}


def _export_params(qd):
    t = table_params(qd, R.SORTS)
    return {k: t[k] for k in ("sort", "desc", "search")}


@api(("GET",))
def report(request, domain):
    qd = request.GET
    return report_json(request, domain, "striking", R.striking, {**_params(qd), **table_params(qd, R.SORTS)})


@api(("GET",))
def export(request, domain):
    qd = request.GET
    return export_csv(request, domain, "striking", R.export_rows, {**_params(qd), **_export_params(qd)})
