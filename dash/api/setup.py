from django.db.models import Exists, OuterRef
from django.http import JsonResponse
from django.urls import path

from accounts.ratelimit import too_many
from tracker.access import owns_site, sites_for
from tracker.api.common import BadInput, api, body
from tracker.connections import service
from tracker.models import BingSiteDay, Ga4SiteDay, GscSiteDay, Site


SOURCES = {"google": ("gsc_property", GscSiteDay), "bing": ("bing_site_url", BingSiteDay),
           "ga4": ("ga4_property", Ga4SiteDay)}


def without_data(user, source):
    field, days = SOURCES[source]
    sites = sites_for(user).filter(active=True).exclude(**{field: ""})
    sites = sites.exclude(Exists(days.objects.filter(site=OuterRef("pk"))))
    return [s for s in sites.select_related("google_conn", "bing_conn").order_by("domain") if owns_site(user, s)]


@api(("POST",))
def first_sync(request):
    source = body(request).get("source") or "google"
    if source not in SOURCES:
        raise BadInput("Unknown source.")
    sites = without_data(request.user, source)
    if too_many("first-sync-all", request.user.pk, 10, 3600):
        raise BadInput("You started this many times. Try again in an hour.", code="rate_limited", status=429)
    Site.objects.filter(pk__in=[s.pk for s in sites]).update(backfill_pending=True)
    domains = [s.domain for s in sites]
    if domains:
        service.start_backfill(domains)
    return JsonResponse({"ok": True, "sites": domains}, status=202)


urlpatterns = [path("setup/first-sync/", first_sync, name="setup_first_sync")]
