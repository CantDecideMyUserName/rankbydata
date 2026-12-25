from django.http import JsonResponse
from django.urls import path

from accounts.ratelimit import too_many
from reports import colors, design
from reports.common import edit_site
from reports.models import ReportDesign
from tracker.access import can_edit
from tracker.api.common import BadInput, api, body, get_site
from tracker.sitechoice import visible_sites


def _clean(request):
    data = body(request)
    if data.get("logo") and too_many("report-logo", request.user.pk, 20, 3600):
        raise BadInput("Up to 20 logos an hour. Try again later.", code="rate_limited", status=429)
    try:
        return design.clean(data)
    except ValueError as e:
        raise BadInput(str(e)) from None


def _sites(user):
    sites = [s for s in visible_sites(user).filter(active=True).select_related("google_conn__owner", "bing_conn__owner")
             .order_by("domain") if can_edit(user, s)]
    own = set(ReportDesign.objects.filter(site__in=sites).values_list("owner_id", "site_id"))
    return [{"domain": s.domain, "name": s.name, "own": (getattr(design.holder_of(s), "pk", None), s.pk) in own}
            for s in sites]


@api(("GET", "PUT"))
def usual(request):
    holder = design.holder_for(request.user)
    if request.method == "PUT":
        design.save(holder, None, _clean(request))
    return JsonResponse({"ok": True, "design": design.as_json(design.row_of(holder)), "sites": _sites(request.user)})


@api(("GET", "PUT", "DELETE"))
def one_site(request, domain):
    site = get_site(request.user, domain) if request.method == "GET" else edit_site(request.user, domain)
    holder = design.holder_of(site)
    if request.method == "PUT":
        design.save(holder, site, _clean(request))
    if request.method == "DELETE":
        ReportDesign.objects.filter(owner=holder, site=site).delete()
    own = design.row_of(holder, site)
    usual_one = design.as_json(design.row_of(holder))
    return JsonResponse({"ok": True, "own": own is not None, "design": design.as_json(own) if own else usual_one,
                         "usual": usual_one})


@api(("GET",))
def shades(request):
    try:
        color = colors.clean(request.GET.get("color"))
    except ValueError as e:
        raise BadInput(str(e)) from None
    return JsonResponse({"ok": True, "color": color, "vars": colors.shades(color)})


urlpatterns = [
    path("report-design/", usual, name="report_design"),
    path("report-design/colors/", shades, name="report_colors"),
    path("s/<str:domain>/report-design/", one_site, name="site_report_design"),
]
