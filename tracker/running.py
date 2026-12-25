from datetime import timedelta

from django.db.models import Q
from django.utils import timezone

from .models import SyncRun

# just over the sync command's limits
DAILY, LONG = timedelta(minutes=45), timedelta(hours=3, minutes=15)
LONG_SPAN = timedelta(days=60)


# older ones were cut off
def open_runs():
    now = timezone.now()
    long = Q(start_date=None) | Q(start_date__lt=now.date() - LONG_SPAN)
    return SyncRun.objects.filter(finished__isnull=True).filter(
        Q(started__gte=now - DAILY) | Q(started__gte=now - LONG) & long)
