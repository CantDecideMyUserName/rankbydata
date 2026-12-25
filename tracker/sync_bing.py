import time
from datetime import timedelta

from django.db import transaction
from django.db.models import Max, Sum

from .models import BingPageWeek, BingQueryPageWeek, BingQueryWeek, BingSiteDay
from .sources import bing
from .sync import _run

QUERY_PAGES = 50
RECENT_WEEKS = 13
PAUSE = 0.3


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


def _core(site):
    rows = _fold(bing.query_stats(site.bing_site_url), _query_key)
    queries = [BingQueryWeek(site=site, week=w, query=q, clicks=a[0], impressions=a[1], position=_position(a))
               for (w, q), a in rows.items()]
    days = {}
    for r in bing.traffic_stats(site.bing_site_url):
        d = bing.to_date(r["Date"])
        days[d] = BingSiteDay(site=site, date=d, clicks=r["Clicks"], impressions=r["Impressions"])
    weeks = {k[0] for k in rows}
    with transaction.atomic():
        BingQueryWeek.objects.filter(site=site, week__in=weeks).delete()
        BingQueryWeek.objects.bulk_create(queries, batch_size=5000)
        BingSiteDay.objects.filter(site=site, date__in=days.keys()).delete()
        BingSiteDay.objects.bulk_create(days.values(), batch_size=5000)
    return len(queries) + len(days)


def _pages(site):
    rows = _fold(bing.page_stats(site.bing_site_url), _page_key)
    objs = [BingPageWeek(site=site, week=w, page=p, clicks=a[0], impressions=a[1], position=_position(a))
            for (w, p), a in rows.items()]
    with transaction.atomic():
        BingPageWeek.objects.filter(site=site, week__in={k[0] for k in rows}).delete()
        BingPageWeek.objects.bulk_create(objs, batch_size=5000)
    return len(objs)


def top_pages(site, limit=QUERY_PAGES):
    last = BingPageWeek.objects.filter(site=site).aggregate(m=Max("week"))["m"]
    if last is None:
        return []
    since = last - timedelta(weeks=RECENT_WEEKS - 1)
    rows = (BingPageWeek.objects.filter(site=site, week__gte=since).values("page")
            .annotate(c=Sum("clicks"), i=Sum("impressions")).filter(i__gt=0).order_by("-c", "-i", "page"))
    return [r["page"] for r in rows[:limit]]


def _query_pages(site, log):
    total = 0
    for n, page in enumerate(top_pages(site)):
        if n:
            time.sleep(PAUSE)
        rows = _fold(bing.page_query_stats(site.bing_site_url, page), _query_key)
        objs = [BingQueryPageWeek(site=site, week=w, query=q, page=page, clicks=a[0], impressions=a[1],
                                  position=_position(a)) for (w, q), a in rows.items()]
        with transaction.atomic():
            BingQueryPageWeek.objects.filter(site=site, page=page, week__in={k[0] for k in rows}).delete()
            BingQueryPageWeek.objects.bulk_create(objs, batch_size=5000)
        total += len(objs)
    return total


def sync(site, backfill=False, log=print):
    if not site.bing_site_url:
        return []
    return [
        _run(site, "bing", None, None, lambda: _core(site), log),
        _run(site, "bing", None, None, lambda: _pages(site), log, dataset="pages"),
        _run(site, "bing", None, None, lambda: _query_pages(site, log), log, dataset="query_pages"),
    ]
