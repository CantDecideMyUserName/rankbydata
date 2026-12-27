import csv
import io

from django.http import HttpResponse, JsonResponse

from . import engine
from .common import BadInput, get_site, state_errors
from .computed import answer, path_of
from .views import _custom_cell, _keep, choice, direction, number



def decimal(qd, key, default, lo, hi):
    value = qd.get(key, "")
    if value == "":
        return default
    try:
        n = float(value)
    except ValueError:
        raise BadInput(f"{key} must be a number.")
    if n != n:
        raise BadInput(f"{key} must be a number.")
    return max(lo, min(hi, n))


def table_params(qd, sorts, per=100):
    return {"sort": choice(qd, "sort", sorts, None), "desc": direction(qd),
            "search": qd.get("search", "").strip()[:300],
            "page": number(qd, "page", 1, 1, 10 ** 6), "per": number(qd, "per", per, 1, 500)}


def _state(qd):
    eng = engine.load("google")
    with state_errors(eng):
        state = eng.state.parse_state(qd)
        canonical = eng.state.state_to_query(state)
    return eng, state, canonical


def build(request, domain):
    eng, state, _ = _state(request.GET)
    site = get_site(request.user, domain)
    with state_errors(eng):
        return eng.context.build_context(site, state, user=request.user)


def report_data(user, site, qd, name, compute, kwargs=None, material=None, keep=_keep):
    eng, state, canonical = _state(qd)
    return answer(user, site, eng, "google", state, canonical, f"opps:{name}", path_of(compute), kwargs or {},
                  material, keep)


def report_json(request, domain, name, compute, kwargs=None):
    site = get_site(request.user, domain)
    return JsonResponse(report_data(request.user, site, request.GET, name, compute, kwargs))


def csv_response(ctx, name, header, rows):
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(header)
    for row in rows:
        writer.writerow([_custom_cell(None, h, v) for h, v in zip(header, row)])
    resp = HttpResponse(out.getvalue(), content_type="text/csv; charset=utf-8")
    fname = f"{ctx.site.file_name}-{name}-{ctx.range.start}-{ctx.range.end}.csv"
    resp["Content-Disposition"] = f'attachment; filename="{fname}"'
    return resp


def export_csv(request, domain, name, rows_fn, kwargs=None):
    eng = engine.load("google")
    ctx = build(request, domain)
    with state_errors(eng):
        header, rows = rows_fn(ctx, **(kwargs or {}))
        rows = list(rows)
    return csv_response(ctx, name, header, rows)
