from datetime import timedelta

from django.db.models import Max, Sum
from django.http import JsonResponse
from django.urls import path

from tracker.access import roles_on, team_names
from tracker.api.common import api
from tracker.models import GscSiteDay, UserSitePref
from tracker.sitechoice import visible_sites


@api(("GET",))
def sites(request):
    shown = list(visible_sites(request.user).select_related("google_conn__owner", "bing_conn__owner"))
    roles, teams = roles_on(request.user, shown), team_names(request.user, shown)
    days = GscSiteDay.objects.filter(site__in=shown)
    last = days.aggregate(d=Max("date"))["d"]
    since = last - timedelta(days=27) if last else None
    clicks = dict(days.filter(date__gte=since).values_list("site").annotate(c=Sum("clicks"))) if last else {}
    stars = set(UserSitePref.objects.filter(user=request.user, favourite=True).values_list("site_id", flat=True))
    rows = [{"domain": s.domain, "name": s.name, "favourite": s.pk in stars, "has_data": s.pk in clicks,
             "clicks": clicks.get(s.pk, 0), "team": teams[s.pk], "role": roles.get(s.pk, "viewer")} for s in shown]
    rows.sort(key=lambda r: (not r["favourite"], not r["has_data"], -r["clicks"], r["domain"]))
    return JsonResponse({"ok": True, "sites": rows})


urlpatterns = [path("sites/", sites, name="sites")]
