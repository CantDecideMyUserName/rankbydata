import logging
import os
import resource
import signal
import subprocess
import sys
from collections import Counter
from contextlib import suppress
from datetime import datetime, timezone
from pathlib import Path

from django.conf import settings
from django.core.cache import cache
from django.db import connection

from tracker.connections import service

from . import conf, feed, running
from .db import write
from .models import CheckRun, Competitor, site_hosts

log = logging.getLogger(__name__)

PENDING_SECONDS = 45
NEVER = datetime.min.replace(tzinfo=timezone.utc)
_children = []


class Busy(Exception):
    pass


def pending_key(site):
    return "competitors:pending:%s" % site.pk


def is_pending(site):
    stamp = cache.get(pending_key(site))
    if not stamp:
        return False
    since = datetime.fromtimestamp(stamp, tz=timezone.utc)
    # cleared once the spawned check starts
    return not CheckRun.objects.filter(competitor__site=site, started__gte=since).exists()


def mark_pending(site):
    cache.set(pending_key(site), datetime.now(timezone.utc).timestamp() - 1, PENDING_SECONDS)


def owners(site):
    return {conn.owner_id for conn in (site.google_conn, site.bing_conn) if conn is not None}


def _command(args):
    return [sys.executable, str(Path(settings.BASE_DIR) / "manage.py"), "check_competitors", *args]


def spawn(args, keep_fds=()):
    global _children
    # reap finished children
    _children = [p for p in _children if p.poll() is None]
    places = ["--places", ",".join(map(str, keep_fds))] if keep_fds else []
    proc = subprocess.Popen(
        _command([*args, *places]), cwd=settings.BASE_DIR, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL, close_fds=True, start_new_session=True, pass_fds=tuple(keep_fds),
    )
    _children.append(proc)
    log.info("started check pid %s: %s", proc.pid, " ".join(args))
    return proc.pid


def child(args):
    return subprocess.Popen(_command(args), cwd=settings.BASE_DIR, stdin=subprocess.DEVNULL)


def limit_self(seconds):
    os.nice(10)
    # if the job is gone
    signal.alarm(seconds)
    size = conf.get("CHECK_MEMORY")
    # not on macOS
    with suppress(ValueError, OSError):
        resource.setrlimit(resource.RLIMIT_DATA, (size, size))


def _take(name, places, message):
    for n in range(places):
        fd = service.lock("check-%s-%s-%s" % (service.db_tag(), name, n))
        if fd is not None:
            return fd
    raise Busy(message)


def _start(site, args):
    held = []
    account = conf.get("MAX_RUNNING_ACCOUNT")
    try:
        # child keeps them until exit
        for owner in sorted(owners(site)) or ["server"]:
            held.append(_take(owner, account, "You already have %s checks running. Try again when one ends." % account))
        held.append(_take("all", conf.get("MAX_RUNNING"),
                          "Too many checks are running right now. Try again in a few minutes."))
        mark_pending(site)
        return spawn(args, held)
    finally:
        for fd in held:
            os.close(fd)


def check_site(site):
    return _start(site, ["--site", site.domain])


def check_competitor(competitor):
    return _start(competitor.site, ["--competitor", str(competitor.pk)])


# oldest first, within the same limits
def start_waiting():
    rows = Competitor.objects.filter(waiting__isnull=False, active=True, site__active=True, site__platform="").order_by("waiting")
    started, full = 0, []
    for c in rows.select_related("site__google_conn__owner", "site__bing_conn__owner"):
        if owners(c.site) in full or running.is_running(c.domain):
            continue
        mine = Competitor.objects.filter(pk=c.pk)
        # two jobs may end together
        if not write(mine.filter(waiting=c.waiting).update, waiting=None):
            continue
        try:
            check_competitor(c)
            started += 1
        except Busy:
            write(mine.update, waiting=c.waiting)
            full.append(owners(c.site))
        except Exception:
            write(mine.update, waiting=c.waiting)
            raise
    return started


def at_once():
    # SQLite allows one writer
    return 1 if connection.vendor == "sqlite" else conf.get("JOB_CHECKS")


def in_turns(competitors):
    # one per account each round
    rounds, order = Counter(), []
    for c in competitors:
        c.account = min(owners(c.site), default=0)
        order.append((rounds[c.account], c))
        rounds[c.account] += 1
    return [c for _, c in sorted(order, key=lambda row: row[0])]


def pick(waiting, running):
    if not waiting:
        return None
    busy = {host for c in running for host in c.hosts}
    for domain in feed.running_runs().values_list("competitor__domain", flat=True):
        busy |= site_hosts(domain)
    used = Counter(c.account for c in running)
    free = [c for c in waiting if busy.isdisjoint(c.hosts)]
    return min(free, key=lambda c: used[c.account], default=None)
