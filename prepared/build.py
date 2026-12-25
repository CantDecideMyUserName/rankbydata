import logging
import time
from contextlib import nullcontext
from datetime import timedelta

from django.contrib.auth.models import User
from django.http import HttpRequest, QueryDict
from django.urls import resolve
from django.utils import timezone

from tracker import registry
from tracker.analytics.data import share_stores
from tracker.analytics.errors import StateError
from tracker.api.common import BadInput
from tracker.api.computed import prepare
from tracker.models import TopicCluster
from tracker.sources import offline

from . import store
from .models import Report

log = logging.getLogger(__name__)
KEEP_DAYS = 14
MAX_REPORTS = 150
MAX_SECONDS = 180
TOPICS = 3
RANGES = ("28d", "12m")
TODAY = ("today/",)
LISTS = ("queries/", "pages/", "countries/", "devices/", "branded/", "counting/", "new/?kind=queries", "new/?kind=pages",
         "clusters/", "groups/")
GOOGLE = ("chart/", *LISTS, "expand/queries/", "expand/pages/", "expand/tracked/?per=500", "clusters/?limit=100",
          "opps/action/?per=1", "opps/action/", "opps/striking/", "opps/cannibal/", "opps/decay/",
          "opps/decay/heatmap/", "opps/ctr/", "opps/noclicks/", "opps/gems/", "opps/action/lowvalue/", "topics/",
          "topics/?kind=sections", "topics/outside/", "tracked-keywords/")
TOPIC = ("chart/", "pages/?limit=100", "queries/", "opps/cannibal/?per=1", "opps/action/?per=6")
SOURCES = {
    "bing": ("chart/", "queries/", "pages/", "branded/", "counting/", "clusters/"),
    "ga4": ("chart/", "pages/", "sources/", "countries/", "devices/", "events/", "ai/", "groups/"),
}
AI_TRAFFIC = ("ai-traffic/", "ai-traffic/pages/", "ai-traffic/events/")


def default_paths(site):
    out = []
    if registry.connected(site, "google"):
        out += TODAY
        topics = TopicCluster.objects.filter(site=site).order_by("-priority", "order", "id").values_list("id", flat=True)
        for r in RANGES:
            out += [_with(p, f"range={r}") for p in GOOGLE]
            out += [_with(p, f"range={r}&f=cluster:{pk}") for pk in topics[:TOPICS] for p in TOPIC]
    for source, paths in SOURCES.items():
        if registry.connected(site, source):
            out += [_with(f"{source}/{p}", f"range={r}") for r in RANGES for p in paths]
    if registry.connected(site, "ga4"):
        out += [_with(p, f"range={r}") for r in RANGES for p in AI_TRAFFIC]
    return out


def _with(path, query):
    return path + ("&" if "?" in path else "?") + query


# through the page's own endpoint
def _open(site, path):
    path, _, query = path.partition("?")
    request = HttpRequest()
    request.method, request.GET = "GET", QueryDict(query)
    request.user = User(pk=0, username="prepare", is_staff=True)
    request.path = request.path_info = f"/api/s/{site.domain}/{path}"
    match = resolve(request.path_info)
    # GA4 totals need Google
    with nullcontext() if path.startswith(("ga4/", "ai-traffic/")) else offline.no_live():
        return match.func(request, *match.args, **match.kwargs)


def _again(site, ask, used):
    with offline.no_live():
        prepare(site, ask, used)


def _asked(site):
    since = timezone.localdate() - timedelta(days=KEEP_DAYS)
    rows = list(Report.objects.filter(site=site).order_by("-used", "-ms").values_list("pk", "ask", "used"))
    # picked dates come on demand
    keep = [r for r in rows if r[2] >= since and "range=custom" not in r[1]["query"]][:MAX_REPORTS]
    Report.objects.filter(site=site).exclude(pk__in=[r[0] for r in keep]).delete()
    # parts follow their reports
    return [(ask, used) for _, ask, used in keep if "fn" in ask]


@share_stores()
def prepare_site(site, defaults=True, log_line=None):
    if store.site_version(site) is None or store.syncing(site):
        return 0
    began, made = time.monotonic(), 0
    jobs = [(f"{a['name']} {a['query']}", lambda a=a, used=used: _again(site, a, used)) for a, used in _asked(site)]
    if defaults:
        jobs += [(p, lambda p=p: _open(site, p)) for p in default_paths(site)]
    for name, job in jobs:
        if time.monotonic() - began > MAX_SECONDS:
            log.warning("Prepared reports for %s stopped after %s seconds", site.domain, MAX_SECONDS)
            break
        try:
            job()
            made += 1
        except (StateError, BadInput) as e:
            log.info("Not prepared for %s: %s: %s", site.domain, name, e)
        except Exception:  # noqa: BLE001
            # the other reports go on
            log.exception("Report failed for %s: %s", site.domain, name)
    if log_line:
        log_line(f"{site.domain}: {made} reports ready in {time.monotonic() - began:.1f} seconds")
    return made
