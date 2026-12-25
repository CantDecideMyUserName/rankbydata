from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal

from django.db import transaction
from django.db.models import F
from django.utils import timezone

from .models import MICRO, DataJob, DataKey, DataMonth


class LimitReached(Exception):
    pass


def this_month():
    return timezone.now().strftime("%Y-%m")


def micro(amount, up=True):
    return int((Decimal(str(amount)) * MICRO).to_integral_value(ROUND_CEILING if up else ROUND_HALF_UP))


def plain(n):
    return None if n is None else n / MICRO


def total(user, tool, month=None):
    row = DataMonth.objects.filter(user=user, tool=tool, month=month or this_month()).first()
    return (row.used, row.held) if row else (0, 0)


def left(key):
    if key.limit is None:
        return None
    return max(0, key.limit - sum(total(key.user_id, key.tool)))


def hold(user_id, tool, month, amount):
    DataMonth.objects.get_or_create(user_id=user_id, tool=tool, month=month)
    rows = DataMonth.objects.filter(user_id=user_id, tool=tool, month=month)
    limit = DataKey.objects.filter(user_id=user_id, tool=tool).values_list("limit", flat=True).first()
    if limit is not None and amount > 0:
        # one statement, so two cannot pass
        rows = rows.filter(used__lte=limit - amount - F("held"))
    if not rows.update(held=F("held") + amount):
        raise LimitReached


def _month_of(job):
    return DataMonth.objects.filter(user_id=job.user_id, tool=job.tool, month=job.month)


def _write(job, held, used):
    _month_of(job).update(held=F("held") + held, used=F("used") + used)
    DataJob.objects.filter(pk=job.pk).update(held=F("held") + held, used=F("used") + used)
    job.held += held
    job.used += used


def charge(job, amount):
    # counted before the call
    with transaction.atomic():
        extra = amount - job.held
        if extra > 0:
            # write first, SQLite cannot wait otherwise
            DataJob.objects.filter(pk=job.pk).update(held=F("held") + extra)
            hold(job.user_id, job.tool, job.month, extra)
            job.held += extra
        _write(job, -amount, amount)


def settle(job, amount, real):
    over = real - amount
    if over:
        with transaction.atomic():
            # dearer calls eat what is held
            _write(job, -min(job.held, over) if over > 0 else 0, over)


def close(job, state, code="", text="", among=DataJob.OPEN):
    # only once per job
    with transaction.atomic():
        now = timezone.now()
        mine = DataJob.objects.filter(pk=job.pk, state__in=among)
        if not mine.update(state=state, error_code=code, error=text[:300], finished=now, beat=now):
            return False
        held = DataJob.objects.values_list("held", flat=True).get(pk=job.pk)
        if held:
            _write(job, -held, 0)
    job.state, job.error_code, job.error, job.finished = state, code, text[:300], now
    return True
