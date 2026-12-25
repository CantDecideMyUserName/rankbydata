from django.http import JsonResponse
from django.urls import path

from tracker.analytics.opps import action, rules
from tracker.analytics.opps.common import ACTION_KINDS
from tracker.api.common import BadInput, api, get_site
from tracker.api.opps import report_data
from tracker.api.opps_action import _material, _whole
from tracker.api.views import choice, number


def _json(request, domain, name, compute, kwargs):
    site = get_site(request.user, domain)
    return JsonResponse(report_data(request.user, site, request.GET, name, compute, kwargs,
                                    material=_material, keep=_whole))


def _paging(qd, per):
    return {"page": number(qd, "page", 1, 1, 10 ** 6), "per": number(qd, "per", per, 1, 500)}


@api(("GET",))
def left_out(request, domain):
    qd = request.GET
    return _json(request, domain, "action-left-out", action.left_out, {
        "reason": choice(qd, "reason", ("all", *rules.LABELS), "all"),
        "search": qd.get("search", "").strip()[:300], **_paging(qd, 50)})


@api(("GET",))
def queries(request, domain):
    qd = request.GET
    kind, key = qd.get("kind", ""), qd.get("key", "")
    if kind not in ACTION_KINDS or not key:
        raise BadInput("Send the kind and key of a task.")
    return _json(request, domain, "action-queries", action.task_queries,
                 {"kind": kind, "key": key[:2000], **_paging(qd, 100)})


urlpatterns = [
    path("s/<str:domain>/opportunities/left-out/", left_out),
    path("s/<str:domain>/opportunities/queries/", queries),
]
