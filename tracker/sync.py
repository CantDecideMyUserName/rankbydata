from datetime import date, timedelta
from functools import partial

from django.db import transaction
from django.db.models import Max
from django.utils import timezone

from aisearch import sync as aisearch

from .models import (
    GscCountryDay, GscDeviceDay, GscPageDay, GscQueryDay, GscQueryPageDay, GscSiteDay, GscTypePageDay,
    GscTypeSiteDay, SyncRun,
)
from .sources import creds, gsc

GSC_HISTORY_DAYS = 486  # GSC keeps 16 months
REFRESH_DAYS = 5
CHUNK_DAYS = 31
DATASETS = ("country", "device", "types", "query_page", "ai")
TYPES = ("discover", "news", "image", "video")


def _window(model, site, field, backfill):
    if backfill:
        return date.today() - timedelta(days=GSC_HISTORY_DAYS)
    last = model.objects.filter(site=site).aggregate(m=Max(field))["m"]
    if last is None:
        return date.today() - timedelta(days=GSC_HISTORY_DAYS)
    return last - timedelta(days=REFRESH_DAYS)


def _chunks(start, end):
    d = start
    while d <= end:
        e = min(d + timedelta(days=CHUNK_DAYS - 1), end)
        yield d, e
        d = e + timedelta(days=1)


# not closed by this process yet
_open = set()


def _run(site, source, start, end, fn, log, dataset=""):
    run = SyncRun.objects.create(site=site, source=source, start_date=start, end_date=end, dataset=dataset)
    _open.add(run.pk)
    try:
        run.rows = fn()
        run.ok = True
    except Exception as exc:  # noqa: BLE001
        run.error = creds.short_error(exc)
    run.finished = timezone.now()
    run.save()
    _open.discard(run.pk)
    name = f"{source}/{dataset}" if dataset else source
    log(f"{site.domain} {name}: {'ok' if run.ok else 'FAILED'} {run.rows} rows {start}..{end} {run.error[:200]}")
    return run


def _close(runs):
    runs.filter(finished__isnull=True).update(finished=timezone.now())


def close_own():
    _close(SyncRun.objects.filter(pk__in=_open.copy()))
    _open.clear()


# only with the site's lock
def close_left(site):
    _close(SyncRun.objects.filter(site=site))


# an AI answers failure stands alone
def counted(runs):
    return [r for r in runs or [] if r is not None and (r.ok or r.dataset != "ai")]


def sync_gsc(site, backfill=False, log=print):
    if not site.gsc_property:
        return None
    start = _window(GscSiteDay, site, "date", backfill)
    end = date.today()

    def work():
        total = 0
        for a, b in _chunks(start, end):
            q = [
                GscQueryDay(site=site, date=r["keys"][0], query=r["keys"][1][:300], clicks=r["clicks"],
                            impressions=r["impressions"], position=r["position"])
                for r in gsc.fetch(site.gsc_property, a, b, ["date", "query"])
            ]
            p = [
                GscPageDay(site=site, date=r["keys"][0], page=r["keys"][1][:600], clicks=r["clicks"],
                           impressions=r["impressions"], position=r["position"])
                for r in gsc.fetch(site.gsc_property, a, b, ["date", "page"])
            ]
            s = [
                GscSiteDay(site=site, date=r["keys"][0], clicks=r["clicks"], impressions=r["impressions"],
                           position=r["position"])
                for r in gsc.fetch(site.gsc_property, a, b, ["date"])
            ]
            q = list({(x.date, x.query): x for x in q}.values())
            p = list({(x.date, x.page): x for x in p}.values())
            with transaction.atomic():
                for model in (GscQueryDay, GscPageDay, GscSiteDay):
                    model.objects.filter(site=site, date__range=(a, b)).delete()
                GscQueryDay.objects.bulk_create(q, batch_size=5000)
                GscPageDay.objects.bulk_create(p, batch_size=5000)
                GscSiteDay.objects.bulk_create(s, batch_size=5000)
            total += len(q) + len(p) + len(s)
        return total

    return _run(site, "gsc", start, end, work, log)


def _extra_window(site, dataset, model, backfill):
    if backfill:
        return date.today() - timedelta(days=GSC_HISTORY_DAYS)
    rows = model.objects.filter(site=site)
    if model is GscTypeSiteDay:
        rows = rows.filter(search_type__in=TYPES if dataset == "types" else [aisearch.TYPE])
    last = rows.aggregate(m=Max("date"))["m"]
    if last is None:
        # empty dataset: resume after last run
        run = (SyncRun.objects.filter(site=site, source="gsc", dataset=dataset, ok=True)
               .exclude(end_date=None).order_by("-end_date").first())
        last = run.end_date if run else None
    if last is None:
        return date.today() - timedelta(days=GSC_HISTORY_DAYS)
    return last - timedelta(days=REFRESH_DAYS)


def _d(value):
    return date.fromisoformat(value)


def _days(start, end):
    d = start
    while d <= end:
        yield d
        d += timedelta(days=1)


def _sync_dim(site, start, end, model, dim, clean, log):
    total = 0
    for a, b in _chunks(start, end):
        rows = {}
        for r in gsc.fetch(site.gsc_property, a, b, ["date", dim]):
            key = (_d(r["keys"][0]), clean(r["keys"][1]))
            rows[key] = model(site=site, date=key[0], clicks=r["clicks"], impressions=r["impressions"],
                              position=r.get("position", 0), **{dim: key[1]})
        with transaction.atomic():
            model.objects.filter(site=site, date__range=(a, b)).delete()
            model.objects.bulk_create(rows.values(), batch_size=5000)
        total += len(rows)
    return total


def _sync_types(site, start, end, log):
    total = 0
    for a, b in _chunks(start, end):
        days, pages = {}, {}
        for t in TYPES:
            for r in gsc.fetch(site.gsc_property, a, b, ["date"], search_type=t):
                d = _d(r["keys"][0])
                days[(t, d)] = GscTypeSiteDay(site=site, date=d, search_type=t, clicks=r["clicks"],
                                              impressions=r["impressions"], position=_type_pos(t, r))
            for r in gsc.fetch(site.gsc_property, a, b, ["date", "page"], search_type=t):
                key = (t, _d(r["keys"][0]), r["keys"][1][:600])
                pages[key] = GscTypePageDay(site=site, date=key[1], search_type=t, page=key[2], clicks=r["clicks"],
                                            impressions=r["impressions"], position=_type_pos(t, r))
        with transaction.atomic():
            for model in (GscTypeSiteDay, GscTypePageDay):
                model.objects.filter(site=site, date__range=(a, b), search_type__in=TYPES).delete()
            GscTypeSiteDay.objects.bulk_create(days.values(), batch_size=5000)
            GscTypePageDay.objects.bulk_create(pages.values(), batch_size=5000)
        total += len(days) + len(pages)
    return total


def _sync_ai(site, start, end, log):
    return aisearch.sync(site, start, end, _chunks)


def _type_pos(search_type, row):
    # discover has none; 0 means none
    if search_type == "discover" or not row.get("impressions"):
        return None
    return row.get("position")


def _sync_query_page(site, start, end, log):
    total = 0
    active = {_d(r["keys"][0]) for r in gsc.fetch(site.gsc_property, start, end, ["date"]) if r.get("impressions")}
    for day in _days(start, end):
        rows = {}
        # per-day requests return more rows
        found = gsc.fetch(site.gsc_property, day, day, ["query", "page"]) if day in active else ()
        for r in found:
            key = (r["keys"][0][:300], r["keys"][1][:600])
            rows[key] = GscQueryPageDay(site=site, date=day, query=key[0], page=key[1], clicks=r["clicks"],
                                        impressions=r["impressions"], position=r["position"])
        with transaction.atomic():
            GscQueryPageDay.objects.filter(site=site, date=day).delete()
            GscQueryPageDay.objects.bulk_create(rows.values(), batch_size=5000)
        total += len(rows)
        if day.day == 1 or day == end:
            log(f"  {site.domain} query_page {day}: {total} rows so far")
    return total


EXTRA = {
    "country": (GscCountryDay, partial(_sync_dim, model=GscCountryDay, dim="country", clean=lambda v: v[:3].lower())),
    "device": (GscDeviceDay, partial(_sync_dim, model=GscDeviceDay, dim="device", clean=lambda v: v[:10].upper())),
    "types": (GscTypeSiteDay, _sync_types),
    "ai": (GscTypeSiteDay, _sync_ai),
    "query_page": (GscQueryPageDay, _sync_query_page),
}


def sync_gsc_extra(site, backfill=False, datasets=DATASETS, log=print):
    if isinstance(datasets, str):
        datasets = [d.strip() for d in datasets.split(",")]
    unknown = set(datasets) - set(DATASETS)
    if unknown:
        raise ValueError(f"Unknown datasets: {', '.join(sorted(unknown))}")
    if not site.gsc_property:
        return []
    runs = []
    end = date.today()
    for name in DATASETS:
        if name not in datasets:
            continue
        model, work = EXTRA[name]
        start = _extra_window(site, name, model, backfill)
        if name == "ai":
            start = max(start, aisearch.FIRST_DAY)
        runs.append(_run(site, "gsc", start, end, partial(work, site, start, end, log=log), log, dataset=name))
    return runs
