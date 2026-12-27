from datetime import date

from django.db import transaction

from tracker.models import GscTypePageDay, GscTypeSiteDay
from tracker.sources import gsc

from .models import AiCountryDay, AiDeviceDay, AiDiscoverCountryDay

# part of web, part of Discover
TYPE, DISCOVER = TYPES = gsc.AI_TYPES
# Google has nothing earlier
FIRST_DAY = date(2026, 5, 18)
CLEAN = {"page": lambda v: v[:600], "country": lambda v: v[:3].lower(), "device": lambda v: v[:10].upper()}


def _rows(model, site, found, dim=None, **kind):
    out = {}
    for r in found:
        day = date.fromisoformat(r["keys"][0])
        own = {dim: CLEAN[dim](r["keys"][1])} if dim else {}
        out[day, own.get(dim)] = model(site=site, date=day, clicks=r["clicks"], impressions=r["impressions"],
                                       **own, **kind)
    return out.values()


def _save(site, a, b, kind, days, pages, places):
    only = {"search_type": kind}
    made = [(GscTypePageDay, only, _rows(GscTypePageDay, site, pages, "page", search_type=kind))]
    made += [(model, None, _rows(model, site, found, dim)) for model, dim, found in places]
    # last, the next sync starts from it
    made.append((GscTypeSiteDay, only, _rows(GscTypeSiteDay, site, days, search_type=kind)))
    with transaction.atomic():
        return sum(model.objects.replace_days(site, a, b, rows, only=only) for model, only, rows in made)


def sync(site, start, end, chunks, fetched):
    total = 0

    def ask(chunk):
        return tuple(gsc.ask(site, *chunk, ["date", *dims], search_type=TYPE)
                     for dims in (("page",), ("country",), ("device",), ()))

    for (a, b), (pages, countries, devices, days) in fetched(chunks(max(start, FIRST_DAY), end), ask):
        total += _save(site, a, b, TYPE, days, pages,
                       [(AiCountryDay, "country", countries), (AiDeviceDay, "device", devices)])
    return total


# most sites have none, one request tells
def sync_discover(site, start, end, chunks, fetched):
    total, start = 0, max(start, FIRST_DAY)
    live = {date.fromisoformat(r["keys"][0]): r for r in gsc.ask(
        site, start, end, ["date"], search_type=DISCOVER)}
    seen = [d for d, r in live.items() if r["impressions"]]

    def ask(chunk):
        mine = [d for d in seen if chunk[0] <= d <= chunk[1]]
        if not mine:
            return [], []
        return tuple(gsc.ask(site, min(mine), max(mine), ["date", dim], search_type=DISCOVER)
                     for dim in ("page", "country"))

    for (a, b), (pages, countries) in fetched(chunks(start, end) if seen else [(start, end)], ask):
        total += _save(site, a, b, DISCOVER, [r for d, r in live.items() if a <= d <= b], pages,
                       [(AiDiscoverCountryDay, "country", countries)])
    return total
