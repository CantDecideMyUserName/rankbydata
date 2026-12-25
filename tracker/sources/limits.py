import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar

from . import creds

# half of developers.google.com/webmaster-tools/limits
PER_MINUTE = {
    "search": {"property": 600, "account": 600, "project": 20000},
    "inspect": {"property": 300, "project": 7500},
    "other": {"account": 100},
    # measured, Bing names no number
    "bing": {"account": 120},
}
BURST = 2.0
TIME_UP = "Stopped, this site took too long. The next run goes on from here."
_lock = threading.Lock()
# next turn of each key
_next = {}
_until = ContextVar("work_until", default=None)
clock, sleep = time.monotonic, time.sleep


class TimeUp(RuntimeError):
    pass


@contextmanager
def time_limit(seconds):
    outer = _until.get()
    until = clock() + seconds
    token = _until.set(until if outer is None else min(outer, until))
    try:
        yield
    finally:
        _until.reset(token)


def check_time():
    until = _until.get()
    if until is not None and clock() >= until:
        raise TimeUp(TIME_UP)


def _reserve(key, per_minute, now):
    turn = max(_next.get(key, now), now)
    _next[key] = turn + 60 / per_minute
    return turn - BURST - now


def _account(kind):
    return creds.current_bing() if kind == "bing" else creds.current_google()


# this account asked too fast
def pause(kind, seconds):
    key = (kind, "account", _account(kind))
    with _lock:
        _next[key] = max(_next.get(key, 0), clock() + seconds + BURST)


def wait(kind, prop=""):
    check_time()
    who = {"property": prop, "account": _account(kind), "project": ""}
    with _lock:
        now = clock()
        if len(_next) > 5000:
            for key in [k for k, turn in _next.items() if turn < now]:
                del _next[key]
        delay = max(_reserve((kind, level, who[level]), n, now) for level, n in PER_MINUTE[kind].items())
    if delay > 0:
        sleep(delay)
        check_time()


# webmasters/v3/sites/<property>/searchAnalytics/query
def wait_for(url):
    if "/webmasters/v3/sites" not in url:
        check_time()
    elif url.endswith("/searchAnalytics/query"):
        wait("search", url.split("/sites/", 1)[1].split("/", 1)[0])
    else:
        wait("other")
