from datetime import date, timedelta

from django.db import DatabaseError
from django.db.models import Sum
from django.db.models.functions import Length
from django.utils import timezone

from tracker.models import LiveCache

FRESH_RECENT = timedelta(hours=6)
FRESH_OLD = timedelta(days=7)
RECENT_DAYS = 4
# compressed bytes, far above normal use
MOST_SITE = 30 * 1024 * 1024
MOST_ALL = 1024 * 1024 * 1024


def read(key):
    hit = LiveCache.objects.filter(key=key, expires__gt=timezone.now()).first()
    return None if hit is None else hit.payload


def write(site, key, payload, end):
    now = timezone.now()
    fresh = FRESH_RECENT if end >= date.today() - timedelta(days=RECENT_DAYS) else FRESH_OLD
    try:
        # one statement, avoids SQLite lock upgrade
        LiveCache.objects.bulk_create([LiveCache(key=key, site=site, payload=payload, expires=now + fresh)],
                                      update_conflicts=True, unique_fields=["key"],
                                      update_fields=["payload", "created", "expires"])
        LiveCache.objects.filter(site=site, expires__lte=now).delete()
        _trim(LiveCache.objects.filter(site=site), MOST_SITE)
    except DatabaseError:
        pass


# soonest to expire goes first
def _trim(rows, most):
    rows = rows.annotate(size=Length("payload"))
    over = (rows.aggregate(n=Sum("size"))["n"] or 0) - most
    drop = []
    if over > 0:
        for pk, size in rows.order_by("expires", "pk").values_list("pk", "size").iterator():
            if over <= 0:
                break
            drop.append(pk)
            over -= size
    return sum(LiveCache.objects.filter(pk__in=drop[i:i + 500]).delete()[0] for i in range(0, len(drop), 500))


def prune(days=None):
    now = timezone.now()
    gone = LiveCache.objects.filter(expires__lte=now).delete()[0]
    if days is not None:
        gone += LiveCache.objects.filter(created__lt=now - timedelta(days=days)).delete()[0]
    return gone + _trim(LiveCache.objects.all(), MOST_ALL)
