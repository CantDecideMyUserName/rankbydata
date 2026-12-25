from datetime import datetime, timedelta, timezone

from django.db import transaction
from django.db.models import F

from .connections.service import mark
from .crypto import CryptoError, decrypt
from .models import ClarityConnection, ClarityDay
from .sources import clarity
from .sync import _run


def utc_today():
    return datetime.now(timezone.utc).date()


def snapshot_day():
    # the API sends the last 24 hours
    return (datetime.now(timezone.utc) - timedelta(hours=12)).date()


def _reserve(conn):
    today = utc_today()
    rows = ClarityConnection.objects.filter(pk=conn.pk)
    rows.exclude(calls_day=today).update(calls_day=today, calls=0)
    if not rows.filter(calls__lt=clarity.DAILY_LIMIT).update(calls=F("calls") + 1):
        raise clarity.LimitReached("Clarity's limit of 10 requests a day is used up. Try again tomorrow.")


def has_room(site):
    # a full update takes 5 requests
    used = ClarityConnection.objects.filter(site=site, calls_day=utc_today()).values_list("calls", flat=True).first()
    return (used or 0) + len(clarity.DIMS) <= clarity.DAILY_LIMIT


def pull(conn, dim):
    try:
        token = decrypt(conn.secret)
    except CryptoError as e:
        raise clarity.ClarityError(str(e)) from None
    _reserve(conn)
    return clarity.parse(clarity.fetch(token, dim), dim)


def store(conn, dim, rows, day=None):
    day = day or snapshot_day()
    objs = [ClarityDay(site_id=conn.site_id, project_id=conn.project_id, date=day, dim=dim, key=key, **row)
            for key, row in rows.items()]
    with transaction.atomic():
        ClarityDay.objects.filter(site_id=conn.site_id, project_id=conn.project_id, date=day, dim=dim).delete()
        ClarityDay.objects.bulk_create(objs, batch_size=1000)
    return len(objs)


def sync(site, dims=None, log=print):
    conn = ClarityConnection.objects.filter(site=site).first()
    if conn is None:
        return []
    runs, day = [], snapshot_day()
    for dim in dims or clarity.DIMS:
        run = _run(site, "clarity", day, day, lambda: store(conn, dim, pull(conn, dim), day), log, dataset=dim)
        runs.append(run)
        if not run.ok:
            break
    mark(conn, "" if runs[-1].ok else runs[-1].error)
    return runs
