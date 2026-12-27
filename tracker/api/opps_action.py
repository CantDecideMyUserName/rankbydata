from django.db.models import Count, Max
from django.http import JsonResponse
from django.utils import timezone

from tracker.analytics import indexing as idx
from tracker.analytics.opps import action as A
from tracker.analytics.opps import results as R
from tracker.analytics.opps.common import ACTION_KINDS
from tracker.models import IndexSetting, OppAction

from . import engine
from .common import BadInput, api, body, cache_key, cached, get_site, state_errors
from .opps import build, csv_response, export_csv, report_data
from .views import _keep, choice, number


def _material(site):
    agg = OppAction.objects.filter(site=site).aggregate(n=Count("id"), last=Max("updated"))
    # indexing box reads live checks
    index = list(IndexSetting.objects.filter(site=site).values_list(
        "enabled", "last_run", "quota_day", "quota_used", "discovered_at"))
    # some rules count days from today
    return (timezone.localdate().isoformat(), agg["n"], agg["last"].isoformat() if agg["last"] else None, index)


# no cache after a Google error
def _whole(body):
    return _keep(body) and not body.get("partial")


def _plan_params(qd):
    return {"tab": choice(qd, "tab", A.TABS, "todo"), "kind": choice(qd, "kind", A.KINDS, "all")}


def action_data(user, site, qd, kwargs):
    out = report_data(user, site, qd, "action", A.action_report, kwargs, material=_material, keep=_whole)
    if out.get("indexing") is None:
        return out
    key = cache_key(site, user, "opps:indexing", _material(site))
    return {**out, "indexing": cached(key, lambda: idx.action_items(site))}


@api(("GET",))
def report(request, domain):
    qd = request.GET
    kwargs = {**_plan_params(qd), "page": number(qd, "page", 1, 1, 10 ** 6), "per": number(qd, "per", 100, 1, 500)}
    return JsonResponse(action_data(request.user, get_site(request.user, domain), qd, kwargs))


@api(("GET",))
def lowvalue(request, domain):
    qd = request.GET
    kwargs = {"max_clicks": number(qd, "max_clicks", A.LOW_CLICKS, 0, 1000),
              "months": number(qd, "months", A.LOW_MONTHS, 1, 16),
              "page": number(qd, "lp", 1, 1, 10 ** 6), "per": number(qd, "per", 100, 1, 500)}
    site = get_site(request.user, domain)
    return JsonResponse(report_data(request.user, site, qd, "action-lowvalue", A.low_value, kwargs,
                                    material=_material, keep=_whole))


def results_data(user, site, kwargs):
    key = cache_key(site, user, "opps:results", [sorted(kwargs.items()), list(_material(site))])
    return cached(key, lambda: {"ok": True, **R.results(site, **kwargs)})


@api(("GET",))
def results(request, domain):
    site = get_site(request.user, domain)
    qd = request.GET
    return JsonResponse(results_data(request.user, site, {
        "kind": choice(qd, "kind", ("all", *ACTION_KINDS), "all"),
        "page": number(qd, "page", 1, 1, 10 ** 6), "per": number(qd, "per", 100, 1, 500)}))


@api(("POST",))
def items(request, domain):
    site = get_site(request.user, domain)
    data = body(request)
    kind, key = data.get("kind"), data.get("key")
    existed = isinstance(key, str) and OppAction.objects.filter(
        site=site, kind=kind, key_hash=OppAction.hash_key(key)).exists()
    try:
        row = A.set_status(site, request.user, kind, key, data.get("status"), data.get("note"),
                           data.get("done_on"))
    except ValueError as e:
        raise BadInput(str(e))
    return JsonResponse({"ok": True, "item": A.row_json(row)}, status=200 if existed else 201)


@api(("PATCH", "DELETE"))
def item(request, domain, pk):
    site = get_site(request.user, domain)
    row = OppAction.objects.filter(site=site, pk=pk).first()
    if row is None:
        raise BadInput("Item not found.", code="not_found", status=404)
    if request.method == "DELETE":
        row.delete()
        return JsonResponse({"ok": True})
    data = body(request)
    if not {"status", "note", "done_on"} & set(data):
        raise BadInput("Send a status or a note.")
    try:
        if "status" in data:
            row.status = A.clean_status(data["status"])
        if "note" in data:
            row.note = A.clean_note(data["note"]) or ""
        if "done_on" in data:
            if row.status != "done":
                raise ValueError("Only a finished item has a finish date.")
            row.done_on = A.clean_done_on(data["done_on"])
    except ValueError as e:
        raise BadInput(str(e))
    row.user = request.user
    row.save()
    return JsonResponse({"ok": True, "item": A.row_json(row)})


@api(("GET",))
def export(request, domain):
    qd = request.GET
    if choice(qd, "part", ("plan", "lowvalue"), "plan") == "lowvalue":
        ctx = build(request, domain)
        with state_errors(engine.load("google")):
            header, rows = A.export_rows(ctx, "lowvalue")
        resp = csv_response(ctx, "low-value-pages", header, rows)
        # name by the 6 month window
        start, end = A._window(ctx, A.LOW_MONTHS)
        resp["Content-Disposition"] = f'attachment; filename="{ctx.site.file_name}-low-value-pages-{start}-{end}.csv"'
        return resp
    return export_csv(request, domain, "action", A.export_rows, {"part": "plan", **_plan_params(qd)})
