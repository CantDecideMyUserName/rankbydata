import logging
import os
import threading
import time
from collections import Counter
from contextlib import contextmanager

from django.db import connections

log = logging.getLogger(__name__)
BUSY = object()
POLL = 1.0
SLOT_WAIT = 6 * 3600
BUSY_WAIT = 1800


# the first free lock
@contextmanager
def hold(names, wait=0):
    from tracker.connections import service

    until = time.monotonic() + wait
    while True:
        fd = next((fd for n in names if (fd := service.lock(n)) is not None), None)
        if fd is not None or time.monotonic() >= until:
            break
        time.sleep(POLL)
    try:
        yield fd is not None
    finally:
        if fd is not None:
            os.close(fd)


def run(items, work, workers=1, group=lambda item: None, seconds=None):
    waiting, busy, done, lock = list(items), Counter(), [], threading.Lock()
    until = time.monotonic() + seconds if seconds else None
    # one account, half the places
    most = max(1, workers // 2)

    def take():
        with lock:
            if not waiting or (until and time.monotonic() >= until):
                return None
            n = next((n for n, x in enumerate(waiting) if busy[group(x)] < most), 0)
            item = waiting.pop(n)
            busy[group(item)] += 1
            return item

    def loop():
        while (item := take()) is not None:
            try:
                done.append((item, work(item), None))
            except Exception as e:  # noqa: BLE001
                # the others go on
                log.exception("Failed: %s", item)
                done.append((item, None, e))
            finally:
                with lock:
                    busy[group(item)] -= 1

    def thread():
        try:
            loop()
        finally:
            connections.close_all()

    workers = min(workers, len(waiting))
    if workers <= 1:
        loop()
    else:
        threads = [threading.Thread(target=thread, name=f"work-{n}", daemon=True) for n in range(workers)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
    return done, waiting


def account(site):
    return ("google", site.google_conn_id) if site.google_conn_id else ("bing", site.bing_conn_id)


# SQLite takes one writer
def most_workers(wanted, setting):
    db = connections["default"]
    # threads cannot see this transaction
    alone = db.vendor == "sqlite" or db.in_atomic_block
    return wanted or (1 if alone else setting)


# never one site twice
def run_sites(kind, sites, work, workers, slots, lock_name, seconds=None, share=False,
              say=lambda text: None):
    from tracker.connections.service import db_tag, site_lock

    free = [f"{slots}-slot-{db_tag()}-{n}" for n in range(workers)]
    used = []

    def one(site, wait=0):
        with hold([site_lock(kind, lock_name(site))], wait) as mine:
            if not mine:
                return BUSY
            if share and used:
                # other runs get a turn
                time.sleep(POLL * 1.5)
            with hold(free, SLOT_WAIT) as slot:
                if not slot:
                    raise RuntimeError("No free place on this server.")
                try:
                    return work(site)
                finally:
                    used.append(site.pk)

    until = time.monotonic() + seconds if seconds else None
    done, left = run(sites, one, workers, account, seconds)
    held = [site for site, out, _ in done if out is BUSY]
    if held:
        rest = max(1, until - time.monotonic()) if until else None
        again, more = run(held, lambda site: one(site, BUSY_WAIT), workers, account, rest)
        for site, out, _ in again:
            if out is BUSY:
                say(f"{site.domain}: skipped, another run is still working on it")
        done, left = done + again, left + more
    if left:
        say(f"{len(left)} sites left for the next run, they go first")
    return [d for d in done if d[1] is not BUSY]
