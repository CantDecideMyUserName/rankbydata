from datetime import timedelta

from django.http import JsonResponse
from django.urls import path
from django.utils import timezone

from tracker import progress
from tracker.analytics.bing.context import data_bounds as bing_bounds
from tracker.analytics.dates import data_bounds as google_bounds
from tracker.analytics.ga4.context import data_bounds as ga4_bounds
from tracker.api.common import BadInput, api, body, get_site
from tracker.mcp import jobs
from tracker.models import SyncRun

# page, sync name, first and last day, days before it is old
SOURCES = {
    "google": ("gsc", google_bounds, 4),
    "bing": ("bing", bing_bounds, 10),
    "ga4": ("ga4", ga4_bounds, 4),
}
# field that says it is connected
LINKED = {"google": "gsc_property", "bing": "bing_site_url", "ga4": "ga4_property"}
NAMES = {"google": "Search Console", "bing": "Bing", "ga4": "Google Analytics"}
WAIT = timedelta(minutes=15)
# same as the server timer
AGAIN = timedelta(hours=6)


def status(site, source):
    name, bounds, limit = SOURCES[source]
    first, through = bounds(site)
    old = bool(first) and (timezone.localdate() - through).days > limit
    runs = SyncRun.objects.filter(site=site, source=name, dataset="")
    last, good = runs.first(), runs.filter(ok=True, finished__isnull=False).first()
    running = jobs.syncing(site, name)
    linked = bool(getattr(site, LINKED[source]))
    pct = progress.loading(site, name)
    running = running or pct is not None
    due = bool(first and linked and not running and site.active and (not last or last.started < timezone.now() - AGAIN))
    return {"through": through.isoformat() if first else None, "old": old, "running": running, "pct": pct, "due": due,
            "checked": good.finished.isoformat() if good else None,
            "failed": bool(old and last and last.finished and not last.ok), "connected": linked}


@api(("GET", "POST"))
def fresh(request, domain):
    site = get_site(request.user, domain)
    source = (body(request) if request.method == "POST" else request.GET).get("source") or "google"
    if source not in SOURCES:
        raise BadInput("Unknown source.")
    if request.method == "POST":
        if not getattr(site, LINKED[source]):
            raise BadInput(f"{NAMES[source]} is not connected for this site.", code="not_connected", status=409)
        start(request.user, site, SOURCES[source][0])
        return JsonResponse({"ok": True, **status(site, source), "running": True})
    return JsonResponse({"ok": True, **status(site, source)})


def start(user, site, name):
    if not site.active:
        raise BadInput("This site is switched off.", code="off", status=409)
    since = timezone.now() - WAIT
    if SyncRun.objects.filter(site=site, source=name, dataset="", started__gte=since).exists():
        raise BadInput("A sync started a few minutes ago. Try again later.", code="wait", status=429)
    if not jobs.start_site_sync(site, name):
        raise BadInput("A sync is already running.", code="running", status=409)


urlpatterns = [path("s/<str:domain>/fresh/", fresh, name="fresh")]
