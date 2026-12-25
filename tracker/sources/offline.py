from contextlib import contextmanager
from contextvars import ContextVar

MESSAGE = "Open the site to see live data for these filters."
SHARED = "Shared links show stored data only. These filters need live data."
_OFF = ContextVar("rt_live_off", default=None)
_ASKED = ContextVar("rt_live_asked", default=None)


@contextmanager
def no_live(message=MESSAGE):
    token = _OFF.set(message)
    try:
        yield
    finally:
        _OFF.reset(token)


# collects every try to go live
@contextmanager
def watch():
    asked = []
    token = _ASKED.set(asked)
    try:
        yield asked
    finally:
        _ASKED.reset(token)
        for what in asked:
            note(what)


def note(what):
    asked = _ASKED.get()
    if asked is not None:
        asked.append(what)


def live_off():
    return _OFF.get() is not None


def message():
    return _OFF.get() or MESSAGE


# why this site gets no live read
def reason(site):
    return message() if live_off() else ""
