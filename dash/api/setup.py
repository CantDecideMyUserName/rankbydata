from django.http import JsonResponse
from django.urls import path

from accounts.ratelimit import too_many
from tracker.access import owns_site, sites_for
from tracker.api.common import BadInput, api, body
from tracker.connections import service
from tracker.models import BingSiteDay, Ga4SiteDay, GscSiteDay, Site


SOURCES = {"google": ("gsc_property", GscSiteDay), "bing": ("bing_site_url", BingSiteDay),
           "ga4": ("ga4_property", Ga4SiteDay)}
LATER = {"bing": service.start_bing, "ga4": service.start_analytics}


def without_data(user, source):
    field, days = SOURCES[source]
    sites = sites_for(user).filter(active=True).exclude(**{field: ""})
    sites = [s for s in sites.select_related("google_conn", "bing_conn").order_by("domain") if owns_site(user, s)]
    have = set(days.objects.filter(site__in=sites).order_by().values_list("site_id", flat=True).distinct())
    return [s for s in sites if s.pk not in have]


@api(("POST",))
def first_sync(request):
    source = body(request).get("source") or "google"
    if source not in SOURCES:
        raise BadInput("Unknown source.")
    sites = without_data(request.user, source)
    if too_many("first-sync-all", request.user.pk, 10, 3600):
        raise BadInput("You started this many times. Try again in an hour.", code="rate_limited", status=429)
    # Google is there, only this one is missing
    beside = [s.domain for s in sites if source in LATER and s.gsc_property and not s.backfill_pending]
    if beside:
        LATER[source](beside)
    # a running import clears the mark once
    first = [s for s in sites if s.domain not in beside and (s.backfill_pending or not service.first_running(s))]
    if first:
        Site.objects.filter(pk__in=[s.pk for s in first]).update(backfill_pending=True)
        service.start_backfill([s.domain for s in first])
    return JsonResponse({"ok": True, "sites": [s.domain for s in sites]}, status=202)


urlpatterns = [path("setup/first-sync/", first_sync, name="setup_first_sync")]
