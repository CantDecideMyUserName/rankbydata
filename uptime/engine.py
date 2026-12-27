import logging
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone as tz

from django.db import transaction
from django.db.models import F, Q, Sum
from django.utils import timezone

from competitors.models import site_hosts
from tracker.connections import service

from . import look, mails
from .models import Registry, Watch, WatchDay, WatchEvent, WatchPerson

log = logging.getLogger(__name__)
EVERY, STEP = timedelta(hours=4), timedelta(minutes=15)
START = datetime(2026, 1, 1, tzinfo=tz.utc)
AGAIN, APART = timedelta(minutes=4), timedelta(minutes=3)
# older bad checks prove nothing
STALE = timedelta(hours=1)
# a little under the timer's steps
SOON, SELDOM = timedelta(minutes=10), timedelta(minutes=55)
LONG_DOWN = timedelta(days=1)
LATE = EVERY + timedelta(hours=1)
CERT_EVERY = timedelta(hours=20)
DOMAIN_NEAR = 45
LIST_AGE = timedelta(days=7)
CERT_MARKS, DOMAIN_MARKS = (1, 3, 7, 14), (1, 7, 14, 30)
KEEP = timedelta(days=400)
THREADS = 8


def switch(site, on, user=None):
    w, _ = Watch.objects.get_or_create(site=site)
    if on and not w.on:
        now = timezone.now()
        w.on, w.since, w.next_at, w.url, w.state, w.reason, w.failed = True, now, now, "", "", "", None
        w.answered = w.cert_checked = w.domain_next = None
        w.save()
    elif not on and w.on:
        w.on, w.state, w.next_at, w.failed, w.reason = False, "", None, None, ""
        w.save()
        WatchEvent.objects.filter(site=site, kind=WatchEvent.DOWN, end=None).update(end=timezone.now())
    if on and user:
        WatchPerson.objects.get_or_create(user=user, site=site)
    if on:
        start(site)
    return w


def start(site):
    try:
        service.spawn(["watch_sites", "--site", site.domain])
    except OSError:
        log.exception("could not start watch_sites")


def turn(w, now):
    # each site has its own quarter
    first = START + w.pk % (EVERY // STEP) * STEP
    return first + (now - first) // EVERY * EVERY


def servers():
    row = Registry.objects.first()
    if row is None or row.fetched < timezone.now() - LIST_AGE:
        found = look.registries()
        if found:
            Registry.objects.update_or_create(pk=row.pk if row else None, defaults={"servers": found, "fetched": timezone.now()})
            return found
    # an old list beats none
    return row.servers if row else None


def _look(w, now, book):
    # runs in a thread, no database
    out = look.home(w.url, w.site.domain, site_hosts(w.site.domain))
    address = out["url"]
    if "cert" not in out and (w.cert_checked is None or w.cert_checked < now - CERT_EVERY) and (out["ok"] or address.startswith("https:")):
        out["cert"] = look.certificate(address.split("/")[2]) if address.startswith("https:") else {
            "end": None, "start": None, "by": "", "note": look.CERT_NONE}
    if book is not None and (w.domain_next is None or w.domain_next <= now):
        out["domain"] = look.domain(w.site.domain, book)
    return out


def run(sites, now=None):
    """Checks what is due. None when another run is busy."""
    fd = service.lock(service.site_lock("uptime", "all"))
    if fd is None:
        return None
    try:
        now = now or timezone.now()
        due = list(Watch.objects.filter(site__in=sites, site__platform="", on=True).filter(Q(next_at=None) | Q(next_at__lte=now)).select_related("site"))
        if not due:
            return {"checked": 0, "down": 0, "again": False, "lines": mails.deliver(now)}
        book = servers() if any(w.domain_next is None or w.domain_next <= now for w in due) else None
        with ThreadPoolExecutor(THREADS) as pool:
            found = list(pool.map(lambda w: _safe(w, now, book), due))
        found = [(w, r) for w, r in zip(due, found) if r]
        # our own line may be broken
        if found and not any(r["ok"] for _, r in found) and not look.line_works():
            return {"checked": 0, "down": 0, "again": False, "lines": ["this server has no connection, nothing was counted"]}
        for w, r in found:
            save(w, r, now)
        return {"checked": len(found), "down": sum(w.state == Watch.DOWN for w, _ in found),
                "again": any(w.failed and w.state != Watch.DOWN for w, _ in found), "lines": mails.deliver(now)}
    finally:
        os.close(fd)


def _safe(w, now, book):
    try:
        return _look(w, now, book)
    except Exception as e:  # noqa: BLE001
        log.warning("%s could not be checked: %s", w.site.domain, type(e).__name__)
        return None


def save(w, r, now):
    with transaction.atomic():
        fresh = Watch.objects.select_for_update().filter(pk=w.pk, on=True, since=w.since).first()
        # turned off meanwhile
        if fresh is None:
            return
        _state(w, r, now)
        if "cert" in r:
            _cert(w, r["cert"], now)
        if "domain" in r:
            _domain(w, r["domain"], now)
        w.save()


def _long(w, now):
    return bool(w.failed) and now - w.failed > LONG_DOWN


def _state(w, r, now):
    w.checked, w.status, w.reason = now, r["status"], r["reason"]
    if r["ok"]:
        w.url = r["url"]
        if w.state == Watch.DOWN:
            WatchEvent.objects.filter(site=w.site, kind=WatchEvent.DOWN, end=None).update(end=now)
        w.state, w.failed, w.answered, w.next_at = Watch.UP, None, now, turn(w, now) + EVERY
    elif w.state == Watch.DOWN:
        w.next_at = now + (SELDOM if _long(w, now) else SOON)
    elif w.failed is None or now - w.failed > STALE:
        # one bad check proves nothing
        w.failed, w.next_at = now, now + AGAIN
        return
    elif now - w.failed < APART:
        w.next_at = now + AGAIN
        return
    else:
        w.state, w.next_at = Watch.DOWN, now + SOON
        WatchEvent.objects.create(site=w.site, kind=WatchEvent.DOWN, start=w.failed, reason=w.reason)
    _count(w, r["ok"], now)


def _count(w, ok, now):
    # extra looks do not count
    if w.counted == turn(w, now):
        return
    w.counted = turn(w, now)
    row, _ = WatchDay.objects.get_or_create(site=w.site, day=now.date())
    WatchDay.objects.filter(pk=row.pk).update(checks=F("checks") + 1, answered=F("answered") + int(ok))


def _warn(site, kind, end, days, marks, now):
    mark = 0 if days < 0 else next((m for m in marks if days <= m), None)
    if mark is not None:
        WatchEvent.objects.get_or_create(site=site, kind=kind, expires=end, mark=mark, defaults={"start": now})


def cert_days(end, now):
    return -1 if end <= now else (end.date() - now.date()).days


def _cert(w, c, now):
    w.cert_checked, w.cert_note = now, c["note"]
    if c["note"] == look.CERT_UNREAD and w.cert_end:
        return
    w.cert_end, w.cert_start, w.cert_from = c["end"], c["start"], c["by"]
    if not c["end"] or c["end"] <= now:
        # then the site counts as down
        return
    left, life = c["end"] - now, c["end"] - c["start"]
    # short ones renew late by design
    if left < life * 0.3:
        _warn(w.site, WatchEvent.CERT, c["end"].date(), cert_days(c["end"], now), CERT_MARKS, now)


def _domain(w, d, now):
    w.domain_checked, w.domain_note = now, d["note"]
    w.domain_next = now + timedelta(days=d["days"]) - timedelta(hours=1)
    if d["note"] == look.NO_REGISTRY and w.domain_end:
        return
    w.domain, w.domain_end = d["name"], d["end"]
    if d["end"]:
        days = (d["end"] - now.date()).days
        if days <= DOMAIN_NEAR:
            w.domain_next = now + timedelta(hours=23)
        _warn(w.site, WatchEvent.DOMAIN, d["end"], days, DOMAIN_MARKS, now)


def tally(site, now, days=30):
    return WatchDay.objects.filter(site=site, day__gt=now.date() - timedelta(days=days)).aggregate(
        checks=Sum("checks", default=0), answered=Sum("answered", default=0))


def pace(w, now):
    if w.state != Watch.DOWN:
        return "every 4 hours"
    return "every hour" if _long(w, now) else "every 15 minutes"


def tidy(now=None):
    old = (now or timezone.now()) - KEEP
    WatchDay.objects.filter(day__lt=old.date()).delete()
    return WatchEvent.objects.filter(start__lt=old).exclude(end=None, kind=WatchEvent.DOWN).delete()[0]
