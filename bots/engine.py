import logging
import os
from collections import Counter, defaultdict
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from competitors.models import site_hosts, url_hash
from tracker.connections import service
from tracker.crypto import CryptoError, encrypt

from . import cloudflare, logs, ranges, signin
from .models import CLOUDFLARE, LOG, BotCloudflare, BotDay, BotLog, BotPage

log = logging.getLogger(__name__)
DAY = timedelta(days=1)
PAGES_A_DAY = 500
KEEP_PAGES = 120
LISTS_AGE = timedelta(days=7)
# each keeps a web worker busy
LOGS_AT_ONCE = 2


def today():
    return timezone.now().date()


def store(site, source, date, days, pages, add=False):
    days, pages = Counter(days), Counter(pages)
    old_days, old_pages = (m.objects.filter(site=site, source=source, date=date) for m in (BotDay, BotPage))
    with transaction.atomic():
        if add:
            for r in old_days:
                days[r.bot, r.proof, r.status] += r.visits
            for r in old_pages:
                pages[r.bot, r.proof, r.status, r.path] += r.visits
        old_days.delete()
        old_pages.delete()
        same = {"site": site, "source": source, "date": date}
        BotDay.objects.bulk_create([BotDay(**same, bot=b, proof=p, status=s, visits=n) for (b, p, s), n in days.items() if n])
        if date <= today() - KEEP_PAGES * DAY:
            return
        BotPage.objects.bulk_create([
            BotPage(**same, bot=b, proof=p, status=s, path=path, path_hash=url_hash(path), visits=n)
            for (b, p, s, path), n in pages.most_common(PAGES_A_DAY) if n], batch_size=200)


# Cloudflare

def connect(site, token):
    token = cloudflare.clean(token)
    return _connect(site, token, {"login": False, "secret": encrypt(token), "until": None})


def connect_login(site, found):
    try:
        return _connect(site, found["access_token"], signin.saved(found))
    except Exception:
        signin.revoke(found["refresh_token"])
        raise


def _connect(site, token, how):
    zone, name, plan = cloudflare.zone(token, site.domain)
    cloudflare.limits(token, zone, timezone.now())
    # shows it may read numbers
    cloudflare.anyone(token, zone, site_hosts(site.domain), today() - DAY)
    old = BotCloudflare.objects.filter(site=site).first()
    row, _ = BotCloudflare.objects.update_or_create(site=site, defaults={
        "zone": zone, "zone_name": name, "plan": plan, **how, "last_ok": timezone.now(), "last_error": "",
        "read_to": old.read_to if old and old.zone == zone else None})
    if old:
        _end(old)
    start(site)
    return row


def _end(row):
    try:
        return signin.end(row)
    except (CryptoError, ValueError, KeyError):
        return False


def again(site):
    BotCloudflare.objects.filter(site=site).update(last_error="")
    start(site)


def start(site):
    try:
        service.spawn(["read_bots", "--site", site.domain])
    except OSError:
        log.exception("could not start read_bots")


def read(row):
    fd = service.lock(service.site_lock("bots", row.site_id))
    if fd is None:
        return None
    try:
        return _read(row)
    finally:
        os.close(fd)


def _read(row):
    row.refresh_from_db()
    done, last, hosts = 0, today() - DAY, site_hosts(row.site.domain)
    try:
        token = signin.fresh(row)
        if token is None:
            return done
        limits = cloudflare.limits(token, row.zone, timezone.now())
        date = max(limits.first, row.read_to + DAY) if row.read_to else limits.first
        if date <= last:
            ranges.refresh(age=LISTS_AGE)
        book = ranges.Book()
        while date <= last:
            token = signin.fresh(row)
            if token is None:
                return done
            days, pages = cloudflare.day(token, row.zone, hosts, date, book, limits)
            # disconnected or changed meanwhile
            same = BotCloudflare.objects.filter(pk=row.pk, secret=row.secret)
            if not same.exists():
                return done
            store(row.site, CLOUDFLARE, date, days, pages)
            # no bots, or no visitors at all
            empty = date == last and not days and not cloudflare.anyone(token, row.zone, hosts, date)
            same.update(read_to=date, last_ok=timezone.now(), last_error="empty" if empty else "")
            done, date = done + 1, date + DAY
    except CryptoError:
        _failed(row, "token")
    except cloudflare.CloudflareError as e:
        _failed(row, e.code)
    return done


def _failed(row, code):
    BotCloudflare.objects.filter(pk=row.pk, secret=row.secret).update(last_error=code)


# log files

def _place():
    for i in range(LOGS_AT_ONCE):
        fd = service.lock(f"bot-logs-{service.db_tag()}-{i}")
        if fd is not None:
            return fd
    raise logs.LogError("Other logs are being counted right now. Try again in a minute.")


def count_log(site, read_bytes):
    fd = service.lock(service.site_lock("bot-log", site.pk))
    if fd is None:
        raise logs.LogError("Another log of this site is being counted. Try again in a minute.")
    place = None
    try:
        place = _place()
        ranges.refresh(age=LISTS_AGE)
        seen = list(BotLog.objects.filter(site=site).values_list("first_at", "last_at"))
        found = logs.Count(site, ranges.Book(), timezone.now(), seen).read(logs.lines(read_bytes))
        if found.other and not found.visits and not found.skipped:
            raise logs.LogError(f"This log is for {found.other_host}, not for {site.domain}.")
        return _save(site, found)
    finally:
        for lock in (place, fd):
            if lock is not None:
                os.close(lock)


def _save(site, found):
    by_day = defaultdict(lambda: (Counter(), Counter()))
    for i, counts in enumerate((found.days, found.pages)):
        for (date, *key), n in counts.items():
            by_day[date][i][tuple(key)] += n
    with transaction.atomic():
        for date, (days, pages) in sorted(by_day.items()):
            store(site, LOG, date, days, pages, add=True)
        row = BotLog.objects.create(site=site, added=timezone.now(), first_at=found.first, last_at=found.last, lines=found.lines,
                                    visits=found.visits, skipped=found.skipped)
    row.hidden, row.old = found.hidden, found.old
    return row


def forget_logs(site):
    with transaction.atomic():
        BotLog.objects.filter(site=site).delete()
        BotDay.objects.filter(site=site, source=LOG).delete()
        BotPage.objects.filter(site=site, source=LOG).delete()


def forget_cloudflare(site):
    # the counts stay
    row = BotCloudflare.objects.filter(site=site).first()
    if row is None:
        return True
    row.delete()
    return _end(row)


def tidy():
    return BotPage.objects.filter(date__lte=today() - KEEP_PAGES * DAY).delete()[0]
