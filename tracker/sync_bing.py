from datetime import timedelta

from django.db import transaction
from django.db.models import Max, Sum

from .models import BingPageWeek, BingQueryPageWeek, BingQueryWeek, BingSiteDay
from .sources import bing, limits
from .sync import _run, fetched, tell

QUERY_PAGES = 50
RECENT_WEEKS = 13
# seconds before another try
WAITS = (5, 20, 60)


def _ask(call, *args):
    for wait in WAITS:
        limits.wait("bing")
        try:
            return call(*args)
        except bing.BingBusy:
            limits.pause("bing", wait)
    limits.wait("bing")
    return call(*args)


def _fold(rows, key):
    out = {}
    for r in rows:
        k = key(r)
        c, i = r.get("Clicks") or 0, r.get("Impressions") or 0
        p = r.get("AvgImpressionPosition") or 0
        a = out.setdefault(k, [0, 0, 0.0, 0, 0])
        a[0] += c
        a[1] += i
        if p > 0:
            a[2] += p * i
            a[3] += i
            a[4] = a[4] or p
    return out


def _position(a):
    return round(a[2] / a[3], 2) if a[3] else a[4]


def _text(value):
    # Postgres rejects NUL bytes
    return value.replace("\x00", "")


def _query_key(r):
    return bing.to_date(r["Date"]), _text(r["Query"])[:300].lower()


def _page_key(r):
    return bing.to_date(r["Date"]), _text(r["Query"])[:600]


# days Bing leaves out stay
def _save(model, site, objs):
    field = "week" if hasattr(model, "week") else "date"
    days = {getattr(o, field) for o in objs}
    if days:
        model.objects.replace_days(site, min(days), max(days), objs, only={f"{field}__in": days})
    return len(objs)


def _core(site):
    rows = _fold(_ask(bing.query_stats, site.bing_site_url), _query_key)
    tell(1, 2)
    queries = [BingQueryWeek(site=site, week=w, query=q, clicks=a[0], impressions=a[1], position=_position(a))
               for (w, q), a in rows.items()]
    days = {}
    for r in _ask(bing.traffic_stats, site.bing_site_url):
        d = bing.to_date(r["Date"])
        days[d] = BingSiteDay(site=site, date=d, clicks=r["Clicks"], impressions=r["Impressions"])
    with transaction.atomic():
        return _save(BingQueryWeek, site, queries) + _save(BingSiteDay, site, days.values())


def _pages(site):
    rows = _fold(_ask(bing.page_stats, site.bing_site_url), _page_key)
    objs = [BingPageWeek(site=site, week=w, page=p, clicks=a[0], impressions=a[1], position=_position(a))
            for (w, p), a in rows.items()]
    return _save(BingPageWeek, site, objs)


def top_pages(site, limit=QUERY_PAGES):
    last = BingPageWeek.objects.filter(site=site).aggregate(m=Max("week"))["m"]
    if last is None:
        return []
    since = last - timedelta(weeks=RECENT_WEEKS - 1)
    rows = (BingPageWeek.objects.filter(site=site, week__gte=since).values("page")
            .annotate(c=Sum("clicks"), i=Sum("impressions")).filter(i__gt=0).order_by("-c", "-i", "page"))
    return [r["page"] for r in rows[:limit]]


def _query_pages(site, log):
    objs, weeks = [], {}
    try:
        for page, found in fetched(top_pages(site), lambda page: _ask(bing.page_query_stats, site.bing_site_url, page)):
            rows = _fold(found, _query_key)
            objs += [BingQueryPageWeek(site=site, week=w, query=q, page=page, clicks=a[0], impressions=a[1],
                                       position=_position(a)) for (w, q), a in rows.items()]
            if rows:
                weeks[page] = {k[0] for k in rows}
    finally:
        # one write for all pages
        if objs:
            _save_query_pages(site, objs, weeks)
    return len(objs)


def _save_query_pages(site, objs, weeks):
    found = set().union(*weeks.values())
    span, only = (min(found), max(found)), {"page__in": list(weeks)}
    old = BingQueryPageWeek.objects.filter(site=site, week__range=span, **only)
    # weeks Bing leaves out stay
    kept = [r for r in old if r.week not in weeks[r.page]]
    BingQueryPageWeek.objects.replace_days(site, *span, objs + kept, only=only)


def sync(site, backfill=False, log=print):
    if not site.bing_site_url:
        return []
    return [
        _run(site, "bing", None, None, lambda: _core(site), log),
        _run(site, "bing", None, None, lambda: _pages(site), log, dataset="pages"),
        _run(site, "bing", None, None, lambda: _query_pages(site, log), log, dataset="query_pages"),
    ]
