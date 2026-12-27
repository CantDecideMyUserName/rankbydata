import logging
import os
from collections import defaultdict
from datetime import timedelta
from urllib.parse import urlsplit

from django.db.models import Q, Sum
from django.utils import timezone

from moved.join import moves_of
from tracker.analytics.dates import data_bounds
from tracker.connections import service
from tracker.models import GscPageDay, Site

from . import crux
from .models import SpeedRecord, SpeedSite

log = logging.getLogger(__name__)

DAYS = 28
TOP, LOSING = 40, 20
KEEP = 104
# pages without data, asked less often
AGAIN = timedelta(days=27)
LOCK = "speed"


# {url: [clicks now, clicks before]}
def page_clicks(site):
    _, through = data_bounds(site)
    if through is None:
        return {}
    start, out, name = through - timedelta(days=2 * DAYS - 1), defaultdict(lambda: [0, 0]), moves_of(site).name
    cut = through - timedelta(days=DAYS - 1)
    for old, rows in ((0, Q(date__gte=cut)), (1, Q(date__lt=cut))):
        for page, clicks in (GscPageDay.objects.filter(rows, site=site, date__gte=start, date__lte=through)
                             .order_by().values_list("page").annotate(Sum("clicks"))):
            out[name(page)][old] += clicks
    return dict(out)


def _clean(url):
    # one record per page, no fragments
    p = urlsplit(url)
    return p.scheme in ("http", "https") and p.hostname and not p.fragment and len(url) <= 600


def pages_to_check(clicks):
    urls = [u for u in clicks if _clean(u)]
    top = sorted(urls, key=lambda u: (-clicks[u][0], u))[:TOP]
    lost = sorted((u for u in urls if clicks[u][0] < clicks[u][1]), key=lambda u: (clicks[u][0] - clicks[u][1], u))
    return list(dict.fromkeys([u for u in top if clicks[u][0]] + lost[:LOSING]))


def origin_of(site, clicks):
    # the address most clicks go to
    seen = defaultdict(int)
    for url, (now, before) in clicks.items():
        if _clean(url):
            p = urlsplit(url)
            seen[f"{p.scheme}://{p.netloc}".lower()] += now + before
    return max(seen, key=lambda o: (seen[o], o.startswith("https"))) if seen else f"https://{site.domain}"


def _merge(old, new):
    weeks = {w["end"]: w for w in old}
    weeks.update((w["end"], w) for w in new)
    return [weeks[k] for k in sorted(weeks)][-KEEP:]


def _one(site, url, target, device, rows, now):
    row = rows.get((url, device)) or SpeedRecord(site=site, url=url, device=device)
    if row.pk and url and not row.has_data and row.checked > now - AGAIN:
        return
    try:
        weeks = crux.history(target, device)
    except crux.BadAddress:
        weeks = []
    row.has_data, row.checked = bool(weeks), now
    row.weeks = _merge(row.weeks, weeks)
    row.save()


def check(site):
    now, clicks = timezone.now(), page_clicks(site)
    state, _ = SpeedSite.objects.get_or_create(site=site)
    state.origin, state.error = origin_of(site, clicks), ""
    rows = {(r.url, r.device): r for r in SpeedRecord.objects.filter(site=site)}
    pages = pages_to_check(clicks)
    try:
        state.split = crux.split(state.origin)
        for device, _ in SpeedRecord.DEVICES:
            _one(site, "", {"origin": state.origin}, device, rows, now)
        for url in pages:
            for device, _ in SpeedRecord.DEVICES:
                _one(site, url, {"url": url}, device, rows, now)
    except crux.CruxError as e:
        state.error = str(e)[:200]
        raise
    finally:
        # old answers stay
        if not state.error:
            state.checked = now
        state.asked = None
        state.save()
    return len(pages)


# only sites somebody asked for
def due(done=()):
    qs = Site.websites.filter(active=True, speed__asked__isnull=False).exclude(pk__in=done)
    return qs.order_by("speed__asked", "pk").first()


# Google adds a week on Mondays
def has_new(checked):
    now = timezone.now()
    monday = (now - timedelta(days=now.weekday())).replace(hour=6, minute=0, second=0, microsecond=0)
    return checked < (monday if monday <= now else monday - timedelta(days=7))


def run(say=lambda text: None):
    # one run keeps the shared limit
    fd = service.lock(f"{LOCK}-{service.db_tag()}")
    if fd is None:
        return None
    done = []
    try:
        while (site := due(done)) is not None:
            done.append(site.pk)
            try:
                say(f"{site.domain}: {check(site)} pages")
            except crux.CruxError as e:
                log.warning("speed data stopped at %s: %s", site.domain, e)
                say(f"{site.domain}: stopped, {e}")
                break
    finally:
        os.close(fd)
    return len(done)


def ask(site):
    state, _ = SpeedSite.objects.get_or_create(site=site)
    state.asked = timezone.now()
    state.save(update_fields=["asked"])
    try:
        service.spawn(["check_speed"])
    except OSError:
        # the daily run picks it up
        log.exception("could not start check_speed")
