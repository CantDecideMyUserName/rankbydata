import os
import tempfile
import time
from datetime import timedelta

from django.db.models import Q
from django.utils import timezone

from tracker.connections import service

from .db import write
from .models import CheckRun, site_hosts

INTERRUPTED = "Interrupted"
# no check lives longer
LONGEST = timedelta(hours=6)


class NoLock(Exception):
    pass


# None when somebody holds it
def open_lock(name):
    try:
        return service.lock(name)
    except OSError as exc:
        raise NoLock(str(exc)) from exc


def _lock_name(domain):
    return service.site_lock("check", min(site_hosts(domain), key=len))


# as service.lock names it
def _path(domain):
    return os.path.join(tempfile.gettempdir(), "rank-by-data-%s.lock" % _lock_name(domain))


def _open_runs(domain):
    return CheckRun.objects.filter(competitor__domain__in=site_hosts(domain), finished__isnull=True)


def _process_lives(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        pass
    return True


# process and lock file, kept in the run
def lock_note(domain, fd):
    return [os.getpid(), _path(domain), os.fstat(fd).st_ino]


# a living check with another file than ours
def held_elsewhere(domain, fd):
    file = lock_note(domain, fd)[1:]
    for run in _open_runs(domain):
        pid, *theirs = (run.discovery or {}).get("lock") or [0]
        if pid and theirs != file and timezone.now() - run.started < LONGEST and _process_lives(pid):
            return True
    return False


# one check per domain, held until the process ends
def take(domain, tries=5):
    for n in range(tries):
        if n:
            # somebody may just be looking
            time.sleep(0.2)
        fd = open_lock(_lock_name(domain))
        if fd is None:
            continue
        if held_elsewhere(domain, fd):
            os.close(fd)
            return None
        # old temp files get cleaned up
        os.utime(fd)
        return fd
    return None


# only with the lock: their process is gone
def close_left(domain):
    _open_runs(domain).update(finished=timezone.now(), partial=True, note=INTERRUPTED)


# closes a run that was cut off
def is_running(domain, tries=1):
    try:
        fd = take(domain, tries)
    except NoLock:
        # nobody can tell
        return _open_runs(domain).filter(started__gt=timezone.now() - LONGEST).exists()
    if fd is None:
        return True
    try:
        if _open_runs(domain).exists():
            write(close_left, domain)
    finally:
        os.close(fd)
    return False


def running_runs(**filters):
    runs = CheckRun.objects.filter(finished__isnull=True, **filters)
    gone = [d for d in set(runs.order_by().values_list("competitor__domain", flat=True)) if not is_running(d)]
    return runs.exclude(Q(competitor__domain__in=gone))
