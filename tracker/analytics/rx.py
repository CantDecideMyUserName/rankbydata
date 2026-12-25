import re
import time
from functools import lru_cache

import regex
from regex import _regex_core as core

from .errors import StateError

MAX_LEN = 500
MAX_SIZE = 1500
MAX_DEPTH = 100
STEP = 0.2
SLOW = 0.002
BUDGET = 1.0
CAP = 10.0
SLOW_MSG = "This regex is too slow. Make it simpler."
BIG_MSG = "too complex, make it simpler"
BRACE_MSG = "write a plain { as \\{"


class SlowRegex(StateError):
    def __init__(self, message=SLOW_MSG, raw=None):
        super().__init__(message, raw)


class BadRegex(re.error, ValueError):
    pass


def _parse(pattern, flags):
    # same steps as regex.compile
    while True:
        source = core.Source(pattern)
        info = core.Info(flags, source.char_type)
        info.guess_encoding = core.UNICODE
        source.ignore_space = bool(info.flags & core.VERBOSE)
        try:
            return core._parse_pattern(source, info)
        except core._UnscopedFlagSet:
            flags = info.global_flags


def _size(node, depth=0, loop=False):
    if depth > MAX_DEPTH:
        raise BadRegex(BIG_MSG)
    # regex never frees these captures
    if loop and isinstance(node, core.LookAround) and node.positive and node.subpattern.contains_group():
        raise BadRegex(BIG_MSG)
    # Python reads {e} as text
    if isinstance(node, core.Fuzzy):
        raise BadRegex(BRACE_MSG)
    total, repeat = 1, isinstance(node, core.GreedyRepeat)
    loop = loop or repeat and node.max_count != 1
    for value in vars(node).values():
        for part in value if isinstance(value, (list, tuple)) else (value,):
            if isinstance(part, core.RegexBase):
                total += _size(part, depth + 1, loop)
    if repeat:
        # the minimum is written out
        total *= node.min_count + 1
    return total


@lru_cache(maxsize=1000)
def _measure(pattern, flags):
    return _size(_parse(pattern, flags))


def check(pattern, flags=0):
    if len(pattern) > MAX_LEN:
        raise BadRegex(f"regex can be {MAX_LEN} characters at most")
    try:
        # keeps Python's error messages
        re.compile(pattern, flags)
        if _measure(pattern, flags) > MAX_SIZE:
            raise BadRegex(BIG_MSG)
        return regex.compile(pattern, flags)
    except re.error:
        raise
    except regex.error as e:
        raise BadRegex(e.msg) from None
    except (OverflowError, RecursionError):
        raise BadRegex(BIG_MSG) from None
    except ValueError as e:
        raise BadRegex(str(e)) from None


def safe_search(pattern, flags=0):
    rx = check(pattern, flags)
    spent = [0.0, 0.0]

    def search(s):
        t = time.monotonic()
        try:
            hit = rx.search(s, timeout=STEP) is not None
        except TimeoutError:
            raise SlowRegex() from None
        dt = time.monotonic() - t
        spent[1] += dt
        if dt > SLOW:
            spent[0] += dt
        if spent[0] > BUDGET or spent[1] > CAP:
            raise SlowRegex()
        return hit

    return search
