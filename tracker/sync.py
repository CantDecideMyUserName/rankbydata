from contextvars import ContextVar
from datetime import date, timedelta
from functools import partial

from django.db import transaction
from django.db.models import Max, Min
from django.utils import timezone

from aisearch import sync as aisearch

from . import parallel
from .models import (
    GscCountryDay, GscDeviceDay, GscPageDay, GscQueryDay, GscQueryPageDay, GscSiteDay, GscTypePageDay,
    GscTypeSiteDay, SyncRun,
)
from .sources import creds, gsc

GSC_HISTORY_DAYS = 486  # GSC keeps 16 months
REFRESH_DAYS = 5
CHUNK_DAYS = 31
HELD_ROWS = 50000
KEEP_RUNS_DAYS = 30
DATASETS = ("country", "device", "types", "query_page", *aisearch.TYPES)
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
# run id, percent
_now = ContextVar("sync_run", default=None)
STEP = 2


def tell(n, of):
    now, done = _now.get(), min(99, 100 * n // of) if of else 0
    if now and done >= now[1] + STEP:
        now[1] = done
        SyncRun.objects.filter(pk=now[0]).update(done=done)


# saved in order, counted once saved
def fetched(items, ask):
    items = list(items)
    for n, pair in enumerate(parallel.ahead(items, ask), 1):
        yield pair
        tell(n, len(items))


def _run(site, source, start, end, fn, log, dataset=""):
    run = SyncRun.objects.create(site=site, source=source, start_date=start, end_date=end, dataset=dataset)
    _open.add(run.pk)
    mark = _now.set([run.pk, 0])
    try:
        run.rows = fn()
        run.ok, run.done = True, 100
    except Exception as exc:  # noqa: BLE001
        run.error = creds.short_error(exc)
    finally:
        _now.reset(mark)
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


# only with their lock
def close_left(site, bing=False):
    runs = SyncRun.objects.filter(site=site)
    _close(runs.filter(source="bing") if bing else runs.exclude(source="bing"))


# the newest and the widest ones stay
def prune_runs(site):
    cols = ("id", "source", "dataset", "ok", "started", "start_date", "end_date")
    groups, keep = {}, set()
    for r in SyncRun.objects.filter(site=site).order_by("started", "id").values_list(*cols, named=True):
        groups.setdefault((r.source, r.dataset), []).append(r)
    for rows in groups.values():
        good = [r for r in rows if r.ok]
        keep.add(rows[-1].id)
        if good:
            keep |= {good[-1].id, min(good, key=lambda r: r.start_date or date.max).id,
                     max(good, key=lambda r: r.end_date or date.min).id}
    old = timezone.now() - timedelta(days=KEEP_RUNS_DAYS)
    gone = [r.id for rows in groups.values() for r in rows if r.started < old and r.id not in keep]
    return SyncRun.objects.filter(site=site, pk__in=gone).delete()[0]


# an AI answers failure stands alone
def counted(runs):
    return [r for r in runs or [] if r is not None and (r.ok or r.dataset not in aisearch.TYPES)]


def sync_gsc(site, backfill=False, log=print):
    if not site.gsc_property:
        return None
    start = _window(GscSiteDay, site, "date", backfill)
    end, live = date.today(), {}

    def ask(chunk):
        # nothing to ask for empty months
        if not any(chunk[0] <= d <= chunk[1] for d in live):
            return [], []
        return tuple(gsc.ask(site, *chunk, ["date", dim]) for dim in ("query", "page"))

    def work():
        total = 0
        live.update({_d(r["keys"][0]): r for r in gsc.fetch(site.gsc_property, start, end, ["date"])})
        for (a, b), (queries, pages) in fetched(_chunks(start, end), ask):
            q = [
                GscQueryDay(site=site, date=r["keys"][0], query=r["keys"][1][:300], clicks=r["clicks"],
                            impressions=r["impressions"], position=r["position"])
                for r in queries
            ]
            p = [
                GscPageDay(site=site, date=r["keys"][0], page=r["keys"][1][:600], clicks=r["clicks"],
                           impressions=r["impressions"], position=r["position"])
                for r in pages
            ]
            s = [
                GscSiteDay(site=site, date=r["keys"][0], clicks=r["clicks"], impressions=r["impressions"],
                           position=r["position"])
                for d, r in live.items() if a <= d <= b
            ]
            q = list({(x.date, x.query): x for x in q}.values())
            p = list({(x.date, x.page): x for x in p}.values())
            with transaction.atomic():
                GscQueryDay.objects.replace_days(site, a, b, q)
                GscPageDay.objects.replace_days(site, a, b, p)
                # last, the next sync starts from it
                GscSiteDay.objects.replace_days(site, a, b, s)
            total += len(q) + len(p) + len(s)
        return total

    return _run(site, "gsc", start, end, work, log)


def _extra_window(site, dataset, model, backfill):
    if backfill:
        return date.today() - timedelta(days=GSC_HISTORY_DAYS)
    rows = model.objects.filter(site=site)
    if model is GscTypeSiteDay:
        rows = rows.filter(search_type__in=TYPES if dataset == "types" else [dataset])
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


# a young site has no older days
def _begin(site, start):
    first = GscSiteDay.objects.filter(site=site).aggregate(m=Min("date"))["m"]
    return max(start, first) if first else start


def _sync_dim(site, start, end, model, dim, clean, log):
    total = 0

    def ask(chunk):
        return gsc.ask(site, *chunk, ["date", dim])

    for (a, b), found in fetched(_chunks(_begin(site, start), end), ask):
        rows = {}
        for r in found:
            key = (_d(r["keys"][0]), clean(r["keys"][1]))
            rows[key] = model(site=site, date=key[0], clicks=r["clicks"], impressions=r["impressions"],
                              position=r.get("position", 0), **{dim: key[1]})
        total += model.objects.replace_days(site, a, b, rows.values())
    return total


def _sync_types(site, start, end, log):
    total = 0
    # one request shows the days of each type
    live = {t: {_d(r["keys"][0]): r for r in found} for t, found in parallel.ahead(
        TYPES, lambda t: gsc.ask(site, start, end, ["date"], search_type=t))}

    def ask(chunk):
        return tuple(gsc.ask(site, *chunk, ["date", "page"], search_type=t)
                     if any(chunk[0] <= d <= chunk[1] for d in live[t]) else [] for t in TYPES)

    for (a, b), found in fetched(_chunks(start, end), ask):
        days, pages = {}, {}
        for t, rows in zip(TYPES, found, strict=True):
            for d, r in live[t].items():
                if not a <= d <= b:
                    continue
                days[(t, d)] = GscTypeSiteDay(site=site, date=d, search_type=t, clicks=r["clicks"],
                                              impressions=r["impressions"], position=_type_pos(t, r))
            for r in rows:
                key = (t, _d(r["keys"][0]), r["keys"][1][:600])
                pages[key] = GscTypePageDay(site=site, date=key[1], search_type=t, page=key[2], clicks=r["clicks"],
                                            impressions=r["impressions"], position=_type_pos(t, r))
        with transaction.atomic():
            # days last, the next sync starts there
            for model, rows in ((GscTypePageDay, pages), (GscTypeSiteDay, days)):
                total += model.objects.replace_days(site, a, b, rows.values(), only={"search_type__in": TYPES})
    return total


def _sync_ai(site, start, end, log):
    return aisearch.sync(site, start, end, _chunks, fetched)


def _sync_ai_discover(site, start, end, log):
    return aisearch.sync_discover(site, start, end, _chunks, fetched)


def _type_pos(search_type, row):
    # discover has none; 0 means none
    if search_type == "discover" or not row.get("impressions"):
        return None
    return row.get("position")


def _sync_query_page(site, start, end, log):
    total, held, since = 0, [], start
    active = {_d(r["keys"][0]) for r in gsc.ask(site, start, end, ["date"]) if r.get("impressions")}

    def save(until):
        nonlocal held, since
        if until >= since:
            GscQueryPageDay.objects.replace_days(site, since, until, held)
        held, since = [], until + timedelta(days=1)

    last = start - timedelta(days=1)
    try:
        for day, rows in fetched(_days(start, end), lambda day: _query_page_day(site, day) if day in active else []):
            held += rows
            last = day
            total += len(rows)
            if (day + timedelta(days=1)).day == 1 or len(held) >= HELD_ROWS or day == end:
                save(day)
            if day.day == 1 or day == end:
                log(f"  {site.domain} query_page {day}: {total} rows so far")
    except BaseException:
        save(last)
        raise
    return total


# per-day requests return more rows
def _query_page_day(site, day):
    rows = {}
    for r in gsc.ask(site, day, day, ["query", "page"]):
        key = (r["keys"][0][:300], r["keys"][1][:600])
        rows[key] = GscQueryPageDay(site=site, date=day, query=key[0], page=key[1], clicks=r["clicks"],
                                    impressions=r["impressions"], position=r["position"])
    return list(rows.values())


EXTRA = {
    "country": (GscCountryDay, partial(_sync_dim, model=GscCountryDay, dim="country", clean=lambda v: v[:3].lower())),
    "device": (GscDeviceDay, partial(_sync_dim, model=GscDeviceDay, dim="device", clean=lambda v: v[:10].upper())),
    "types": (GscTypeSiteDay, _sync_types),
    aisearch.TYPE: (GscTypeSiteDay, _sync_ai),
    aisearch.DISCOVER: (GscTypeSiteDay, _sync_ai_discover),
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
        if name in aisearch.TYPES:
            start = max(start, aisearch.FIRST_DAY)
        runs.append(_run(site, "gsc", start, end, partial(work, site, start, end, log=log), log, dataset=name))
    return runs
