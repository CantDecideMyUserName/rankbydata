from datetime import date, timedelta

from django.http import QueryDict

from aisearch.models import AiCountryDay, AiDeviceDay, AiDiscoverCountryDay
from aisearch.sync import FIRST_DAY
from tracker.analytics.context import build_context
from tracker.analytics.state import parse_state
from tracker.models import GscSiteDay, GscTypePageDay, GscTypeSiteDay, Site

LAST = date(2026, 12, 10)
DAY = timedelta(days=1)
A, B, OLD = "https://x.test/shop/a", "https://x.test/blog/b", "https://x.test/shop/old"


def every(start, end):
    while start <= end:
        yield start
        start += DAY


def make_site(domain="x.test", **kw):
    return Site.objects.create(name=domain, domain=domain, gsc_property=f"sc-domain:{domain}", **kw)


def web(site, start, end=LAST, clicks=10):
    GscSiteDay.objects.bulk_create(
        GscSiteDay(site=site, date=d, clicks=clicks, impressions=clicks * 10, position=5) for d in every(start, end))


# 3 clicks a day: 2 on A, 1 on B
def ai(site, start=FIRST_DAY, end=LAST, times=1):
    ds, t = list(every(start, end)), times
    host = f"https://{site.domain}"
    GscTypeSiteDay.objects.bulk_create(
        GscTypeSiteDay(site=site, date=d, search_type="ai", clicks=3 * t, impressions=30 * t) for d in ds)
    GscTypePageDay.objects.bulk_create(
        GscTypePageDay(site=site, date=d, search_type="ai", page=host + p, clicks=c * t, impressions=c * 10 * t)
        for d in ds for p, c in (("/shop/a", 2), ("/blog/b", 1)))
    AiCountryDay.objects.bulk_create(
        AiCountryDay(site=site, date=d, country=k, clicks=c * t, impressions=c * 10 * t)
        for d in ds for k, c in (("gbr", 2), ("usa", 1)))
    AiDeviceDay.objects.bulk_create(
        AiDeviceDay(site=site, date=d, device=k, clicks=c * t, impressions=c * 10 * t)
        for d in ds for k, c in (("MOBILE", 2), ("DESKTOP", 1)))


# Discover 10 clicks a day, 2 of them AI: both on A
def disc(site, start=FIRST_DAY, end=LAST, times=1):
    ds, t, page = list(every(start, end)), times, f"https://{site.domain}/shop/a"
    for kind, clicks in (("discover", 10), ("ai_disc", 2)):
        row = {"search_type": kind, "clicks": clicks * t, "impressions": clicks * 25 * t}
        GscTypeSiteDay.objects.bulk_create(GscTypeSiteDay(site=site, date=d, **row) for d in ds)
        GscTypePageDay.objects.bulk_create(GscTypePageDay(site=site, date=d, page=page, **row) for d in ds)
    AiDiscoverCountryDay.objects.bulk_create(
        AiDiscoverCountryDay(site=site, date=d, country=k, clicks=t, impressions=i * t)
        for d in ds for k, i in (("gbr", 30), ("usa", 20)))


def ctx(site, query="", user=None, kind="ai"):
    return build_context(site, parse_state(QueryDict(f"type={kind}&{query}")), user)
