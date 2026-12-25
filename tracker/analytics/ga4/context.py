from datetime import timedelta

from django.db.models import Max, Min
from django.utils import timezone

from tracker.analytics import context as gcontext
from tracker.models import Ga4SiteDay, Ga4SourceDay

from .filters import compile_filters


def data_bounds(site, state=None):
    agg = Ga4SiteDay.objects.filter(site=site).aggregate(a=Min("date"), b=Max("date"))
    if agg["b"] is None:
        agg = Ga4SourceDay.objects.filter(site=site).aggregate(a=Min("date"), b=Max("date"))
    a, b = agg["a"], agg["b"]
    if b is None:
        return a, timezone.localdate() - timedelta(days=2)
    # newest day may still be filling
    return a, max(a, b - timedelta(days=1))


def _compile(site, filters, user, rng):
    return compile_filters(site, filters, user, rng)


def build_context(site, state, user=None):
    return gcontext.build_context(site, state, user, bounds=data_bounds, compile=_compile)
