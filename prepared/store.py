import hashlib
import json
import logging
import zlib
from contextlib import contextmanager
from contextvars import ContextVar
from functools import lru_cache
from pathlib import Path

from django.core.serializers.json import DjangoJSONEncoder
from django.db import DatabaseError, transaction
from django.db.models import Count, Max
from django.utils import timezone

from moved.join import versions
from tracker.analytics.dates import own_days
from tracker.models import ContentGroup, Keyword, KeywordGroup, SyncRun, TopicCluster
from tracker.running import open_runs

from .models import Report

log = logging.getLogger(__name__)
# quicker answers are not kept
MIN_MS = 50
# a longer run has died
RULES = ("id", "name", "priority", "order", "rules")
_held = ContextVar("prepared_versions", default=None)


def digest(obj):
    return hashlib.sha1(json.dumps(obj, sort_keys=True, default=str).encode()).hexdigest()


@lru_cache(maxsize=1)
def code_version():
    root = Path(__file__).resolve().parent.parent / "tracker"
    files = sorted([*root.glob("analytics/**/*.py"), *root.glob("api/*.py"), root / "indexing" / "status.py",
                    root.parent / "moved" / "join.py"])
    out = hashlib.sha1()
    for f in files:
        out.update(f.read_bytes())
    return out.hexdigest()


# all that changes an answer
def site_state(site):
    held = _held.get()
    if held is not None and site.pk in held:
        return held[site.pk]
    runs = SyncRun.objects.filter(site=site, finished__isnull=False).aggregate(n=Count("id"), last=Max("finished"))
    state = runs["n"], digest([
        code_version(), runs, own_days(site), site.domain, site.name, site.brand_keywords, site.brand_regex,
        site.gsc_property, site.bing_site_url, site.ga4_property,
        list(TopicCluster.objects.filter(site=site).values_list(*RULES)),
        list(ContentGroup.objects.filter(site=site).values_list(*RULES)),
        list(Keyword.objects.filter(site=site).values_list("id", "text", "group_id", "volume")),
        list(KeywordGroup.objects.filter(site=site).values_list("id", "name", "priority")),
        list(site.competitors.values_list("name", "domain", "is_own_site")), versions([site.pk]).get(site.pk),
    ])
    if held is not None:
        held[site.pk] = state
    return state


# None before the first sync
def site_version(site):
    synced, state = site_state(site)
    return state if synced else None


# one answer, one version
@contextmanager
def hold_versions():
    token = _held.set({} if _held.get() is None else _held.get())
    try:
        yield
    finally:
        _held.reset(token)


@contextmanager
def fresh_versions():
    token = _held.set(None)
    try:
        yield
    finally:
        _held.reset(token)


def syncing(site):
    return open_runs().filter(site=site).exists()


def load(site, ask, version):
    row = (Report.objects.filter(site=site, key=digest(ask), version=version).values_list("id", "body", "used").first())
    if row is None:
        return None
    pk, body, used = row
    today = timezone.localdate()
    if used < today:
        _quietly(lambda: Report.objects.filter(pk=pk).update(used=today))
    return json.loads(zlib.decompress(bytes(body)))


def has(site, ask, version):
    return Report.objects.filter(site=site, key=digest(ask), version=version).exists()


def save(site, ask, version, body, ms, used=None):
    data = zlib.compress(json.dumps(body, cls=DjangoJSONEncoder).encode(), 6)
    return _quietly(lambda: Report.objects.update_or_create(
        site=site, key=digest(ask),
        defaults={"version": version, "ask": ask, "body": data, "ms": ms, "used": used or timezone.localdate()}))


# pages work without it
def _quietly(fn):
    try:
        with transaction.atomic():
            return fn()
    except DatabaseError as e:
        log.warning("Prepared report not saved: %s", e)
        return None
