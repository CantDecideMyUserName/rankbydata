from datetime import timedelta

from django.db.models import Min
from django.utils import timezone

from aisearch.sync import TYPES as AI_TYPES

from . import sync, sync_ga4
from .connections import service
from .models import SyncRun

RECENT = timedelta(hours=24)
# sites of one import stay together
TOGETHER = timedelta(hours=3)
# about the seconds each part takes
PARTS = {
    "gsc": {"": 12, **dict.fromkeys(sync.DATASETS, 5), "query_page": 60},
    "ga4": {"": 5, **dict.fromkeys(sync_ga4.DATASETS, 1)},
    "bing": {"": 3, "pages": 1, "query_pages": 20},
}
LINKED = {"gsc": "gsc_property", "bing": "bing_site_url", "ga4": "ga4_property"}


# newest run of each part
def latest(site_ids):
    out = {}
    runs = SyncRun.objects.filter(site__in=site_ids, source__in=PARTS, started__gte=timezone.now() - RECENT)
    for r in runs.order_by("started", "id"):
        out.setdefault(r.site_id, {})[(r.source, r.dataset)] = r
    return out


# weight done, weight in all
def share(source, runs, ended=False):
    parts = PARTS[source]
    over = 0
    for part, weight in parts.items():
        run = runs.get((source, part))
        if run is not None:
            over += weight if run.finished and (run.ok or ended) else 0 if run.finished else weight * run.done / 100
    return over, sum(parts.values())


def percent(over, of):
    return min(99, int(100 * over / of)) if of else 0


# never read in full
def _unread(found):
    good = set(SyncRun.objects.filter(site__in={pk for pk, _ in found}, ok=True).order_by()
               .values_list("site", "source", "dataset").distinct()) if found else ()
    return {(pk, source) for pk, source in found
            if any((pk, source, p) not in good for p in PARTS[source] if p not in AI_TYPES)}


# first import of a source connected later
def later(sites, runs):
    def busy(site, source):
        return service.locked(service.source_lock(site, source)) or any(
            k[0] == source and r.finished is None for k, r in runs.get(site.pk, {}).items())

    return _unread({(s.pk, source) for s in sites if not s.backfill_pending
                    for source in ("bing", "ga4") if getattr(s, LINKED[source]) and busy(s, source)})


# first numbers came just now
def fresh(site_ids):
    rows = SyncRun.objects.filter(site__in=site_ids, source__in=PARTS, ok=True).order_by().values("site", "source")
    since = timezone.now() - TOGETHER
    return {r["site"] for r in rows.annotate(first=Min("started")) if r["first"] > since}


# percent of a first import, or nothing
def loading(site, source):
    if not getattr(site, LINKED[source]):
        return None
    runs = latest([site.pk])
    first = site.backfill_pending and service.first_running(site) and _unread({(site.pk, source)})
    if first or (site.pk, source) in later([site], runs):
        return percent(*share(source, runs.get(site.pk, {})))
    return None
