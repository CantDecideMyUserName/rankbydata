from datetime import date, timedelta

from django.db import transaction

from .models import (
    Ga4CountryDay, Ga4DeviceDay, Ga4EventDay, Ga4NotFoundDay, Ga4PageDay, Ga4SiteDay, Ga4SourceDay, SyncRun,
)
from .sources import ga4
from .sync import REFRESH_DAYS, _chunks, _run, _window

DATASETS = ("site", "country", "device", "events", "notfound")
MAIN = ["sessions", "engagedSessions", "keyEvents", "totalRevenue", "activeUsers"]
NOT_FOUND = ga4.NOT_FOUND_FILTER
SPECS = {
    "pages": (["date", "landingPage", "sessionDefaultChannelGroup"], MAIN + ["screenPageViews"], None),
    "sources": (["date", "sessionSource", "sessionMedium"], MAIN, None),
    "site": (["date"], MAIN + ["screenPageViews"], None),
    "country": (["date", "countryId"], MAIN, None),
    "device": (["date", "deviceCategory"], MAIN, None),
    "events": (["date", "eventName", "isKeyEvent"], ["eventCount", "activeUsers"], None),
    "notfound": (["date", "pagePath", "pageTitle", "sessionSourceMedium"], ["sessions", "screenPageViews"], NOT_FOUND),
}
MODELS = {"site": Ga4SiteDay, "country": Ga4CountryDay, "device": Ga4DeviceDay, "events": Ga4EventDay,
          "notfound": Ga4NotFoundDay}


def _ga4_date(v):
    return date(int(v[:4]), int(v[4:6]), int(v[6:8]))


def _n(v):
    return int(float(v or 0))


def _f(v):
    return round(float(v or 0), 4)


def spec(name, start, end):
    dims, metrics, flt = SPECS[name]
    return {"start": start, "end": end, "dims": dims, "metrics": metrics, "dim_filter": flt}


def _main(m):
    return {"sessions": _n(m[0]), "engaged": _n(m[1]), "key_events": _f(m[2]), "revenue": _f(m[3]),
            "users": _n(m[4])}


def _merge(store, key, values):
    cur = store.get(key)
    if cur is None:
        store[key] = dict(values)
        return
    for k, v in values.items():
        if isinstance(v, bool):
            cur[k] = cur[k] or v
        elif isinstance(v, (int, float)):
            cur[k] += v
        else:
            cur.setdefault(k, v)


def country_code(v):
    v = (v or "").strip().upper()
    return v if len(v) == 2 and v.isalpha() else "ZZ"


def build(site, name, rows):
    store = {}
    for dims, m in rows:
        d = _ga4_date(dims[0])
        if name == "pages":
            vals = {**_main(m), "views": _n(m[5])}
            _merge(store, (d, dims[1][:600], dims[2][:60]), vals)
        elif name == "sources":
            _merge(store, (d, dims[1][:190], dims[2][:60]), _main(m))
        elif name == "site":
            _merge(store, (d,), {**_main(m), "views": _n(m[5])})
        elif name == "country":
            _merge(store, (d, country_code(dims[1])), _main(m))
        elif name == "device":
            _merge(store, (d, (dims[1] or "(not set)").lower()[:20]), _main(m))
        elif name == "events":
            _merge(store, (d, dims[1][:100]), {"is_key_event": dims[2] == "true", "event_count": _n(m[0]),
                                                "users": _n(m[1])})
        elif name == "notfound":
            _merge(store, (d, dims[1][:600], dims[2][:300], dims[3][:250]), {"sessions": _n(m[0]), "views": _n(m[1])})
    out = []
    for key, v in store.items():
        if name == "pages":
            out.append(Ga4PageDay(site=site, date=key[0], page=key[1], channel=key[2], **v))
        elif name == "sources":
            out.append(Ga4SourceDay(site=site, date=key[0], source=key[1], medium=key[2], **v))
        elif name == "site":
            out.append(Ga4SiteDay(site=site, date=key[0], **v))
        elif name == "country":
            out.append(Ga4CountryDay(site=site, date=key[0], country=key[1], **v))
        elif name == "device":
            out.append(Ga4DeviceDay(site=site, date=key[0], device=key[1], **v))
        elif name == "events":
            out.append(Ga4EventDay(site=site, date=key[0], event_name=key[1], **v))
        else:
            out.append(Ga4NotFoundDay(site=site, date=key[0], page_path=key[1], page_title=key[2],
                                      source_medium=key[3], **v))
    return out


def _replace(site, models, start, end, objs):
    with transaction.atomic():
        for model in models:
            model.objects.filter(site=site, date__range=(start, end)).delete()
        for batch in objs:
            batch[0].objects.bulk_create(batch[1], batch_size=5000)


def _core(site, start, end):
    total = 0
    for a, b in _chunks(start, end):
        pages, sources = ga4.batch(site.ga4_property, [spec("pages", a, b), spec("sources", a, b)])
        p, s = build(site, "pages", pages), build(site, "sources", sources)
        _replace(site, (Ga4PageDay, Ga4SourceDay), a, b, [(Ga4PageDay, p), (Ga4SourceDay, s)])
        total += len(p) + len(s)
    return total


def _extra_window(site, name, backfill):
    start = _window(MODELS[name], site, "date", backfill)
    if backfill or MODELS[name].objects.filter(site=site).exists():
        return start
    # empty dataset: resume after last run
    run = (SyncRun.objects.filter(site=site, source="ga4", dataset=name, ok=True)
           .order_by("-end_date").first())
    return run.end_date - timedelta(days=REFRESH_DAYS) if run and run.end_date else start


def sync(site, backfill=False, log=print, datasets=DATASETS, core=True):
    if not site.ga4_property:
        return []
    end = date.today() - timedelta(days=1)
    runs = []
    if core:
        start = _window(Ga4SourceDay, site, "date", backfill)
        runs.append(_run(site, "ga4", start, end, lambda: _core(site, start, end), log))
    plan = [(name, _extra_window(site, name, backfill)) for name in DATASETS if name in datasets]
    got = {}

    # one batch request for every extra
    def fetch():
        if not got:
            try:
                got["rows"] = ga4.batch(site.ga4_property, [spec(name, a, end) for name, a in plan])
            except Exception as exc:  # noqa: BLE001
                got["error"] = exc
        if "error" in got:
            raise got["error"]
        return got["rows"]

    def work(n, name, a):
        objs = build(site, name, fetch()[n])
        _replace(site, (MODELS[name],), a, end, [(MODELS[name], objs)])
        return len(objs)

    for n, (name, a) in enumerate(plan):
        runs.append(_run(site, "ga4", a, end, lambda n=n, name=name, a=a: work(n, name, a), log, dataset=name))
    return runs
