import re
import time
import zlib
from collections import Counter, deque
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

from competitors.models import site_hosts

from .catalogue import HINTS, find
from .models import FAKE, REAL, SAYS
from .ranges import address

MOST_SENT = 50 * 1024 * 1024
MOST_READ = 1024 * 1024 * 1024
SECONDS = 90
CHUNK = 256 * 1024
LONGEST_LINE = 64 * 1024
MOST_PATHS = 200_000
LONGEST_PATH = 500
# days, bots and answers together
MOST_COUNTS = 100_000
OLDEST = timedelta(days=731)
GZIP = b"\x1f\x8b"
TRIED = 200

_quoted = rb'"((?:[^"\\]|\\.)*+)"'
# combined, maybe a host first
LINE = re.compile(rb'(?:([^\s"]+?)(?::\d+)?\s++)?([0-9a-fA-F:.]++)\s++\S++\s++[^\[]*+\[([^\]]++)\]\s++' + _quoted
                  + rb'\s++([1-5]\d\d)\s++\S++(?:\s++' + _quoted + rb'\s++' + _quoted + rb')?')
FILES = re.compile(r"\.(?:css|js|mjs|map|json|png|jpe?g|gif|webp|avif|svg|ico|woff2?|ttf|otf|eot|mp4|webm|mp3)$|^/(?:_next|cdn-cgi)/", re.I)
CONTROLS = re.compile(r"[\x00-\x1f\x7f]")
hints = [h.encode() for h in HINTS]


class LogError(Exception):
    pass


def chunks(read):
    raw = read(CHUNK)
    if not raw:
        raise LogError("This file is empty.")
    if raw[:2] == b"PK":
        raise LogError("This is a zip file. Unpack it first, or send a .gz file.")
    if raw[:2] != GZIP:
        while raw:
            yield raw
            raw = read(CHUNK)
        return
    d, begun = zlib.decompressobj(31), False
    try:
        while raw:
            # small files can unpack huge
            out = d.decompress(raw, CHUNK)
            begun = True
            if out:
                yield out
            raw = d.unconsumed_tail
            if d.eof:
                raw, d, begun = d.unused_data.lstrip(b"\0"), zlib.decompressobj(31), False
                if raw and raw[:1] != GZIP[:1]:
                    return
            raw = raw or read(CHUNK)
    except zlib.error:
        raise LogError("This file is damaged and could not be unpacked.") from None
    if begun:
        raise LogError("This file is not complete. Send it again.")


def lines(read, clock=time.monotonic):
    left, size, end = b"", 0, clock() + SECONDS
    for chunk in chunks(read):
        size += len(chunk)
        if size > MOST_READ:
            raise LogError("This log is over 1 GB when unpacked. Split it by day, then send the parts.")
        if clock() > end:
            raise LogError("This log takes too long to count. Split it by day, then send the parts.")
        found = (left + chunk).split(b"\n")
        left = found.pop()
        if len(left) > LONGEST_LINE:
            left = b""
        yield from found
    if left:
        yield left


def when(text, cache={}):  # noqa: B006
    # 25/Dec/2026:10:00:00 +0100
    hour = cache.get(text[:14] + text[20:])
    if hour is None:
        try:
            hour = datetime.strptime(text[:14].decode() + ":00:00" + text[20:].decode(), "%d/%b/%Y:%H:%M:%S %z").astimezone(timezone.utc)
        except (ValueError, UnicodeDecodeError):
            return None
        if len(cache) > 5000:
            cache.clear()
        cache[text[:14] + text[20:]] = hour
    try:
        return hour + timedelta(minutes=int(text[15:17]), seconds=int(text[18:20]))
    except ValueError:
        return None


def path_of(request):
    parts = request.decode("utf-8", "replace").split(" ")
    if len(parts) < 2 or not parts[1].startswith(("/", "http://", "https://")):
        return None
    try:
        found = urlsplit(parts[1]).path if parts[1][0] == "h" else parts[1].split("?")[0].split("#")[0]
    except ValueError:
        return None
    return CONTROLS.sub("", found)[:LONGEST_PATH] or "/"


class Count:
    # numbers only, no address is kept
    def __init__(self, site, book, now, seen=()):
        self.hosts, self.book, self.seen = site_hosts(site.domain), book, seen
        self.start, self.end = now - OLDEST, now + timedelta(days=1)
        self.days, self.pages = Counter(), Counter()
        self.lines = self.visits = self.skipped = self.other = self.old = 0
        self.other_host = ""
        self.first = self.last = None

    def _near(self, at):
        return bool(at) and self.start <= at <= self.end

    def _span(self, at):
        self.first = at if self.first is None else min(self.first, at)
        self.last = at if self.last is None else max(self.last, at)

    def _mine(self, host):
        host = host.decode("ascii", "replace").lower()
        if "." not in host or address(host) or host in self.hosts:
            return True
        self.other, self.other_host = self.other + 1, host[:100]
        return False

    def _line(self, line):
        m = LINE.match(line)
        if not m or m[7] is None:
            return
        bot = find(m[7].decode("utf-8", "replace"))
        at = bot and when(m[3])
        if not at or m[1] and not self._mine(m[1]):
            return
        if not self._near(at):
            self.old += 1
            return
        self._span(at)
        if any(a <= at <= b for a, b in self.seen):
            self.skipped += 1
            return
        self.visits += 1
        proof, status, path = self.book.proof(bot, m[2].decode()), int(m[5]), path_of(m[4])
        self.days[at.date(), bot.id, proof, status] += 1
        if len(self.days) > MOST_COUNTS:
            raise LogError("This log has too many different days and answers. Split it by month, then send the parts.")
        if path and not FILES.search(path):
            key = at.date(), bot.id, proof, status, path
            if key in self.pages or len(self.pages) < MOST_PATHS:
                self.pages[key] += 1

    def read(self, found):
        ends, matched, named = deque(maxlen=TRIED), 0, 0
        for line in found:
            if not line.strip():
                continue
            self.lines += 1
            ends.append(line)
            if self.lines <= TRIED:
                m = LINE.match(line)
                at = m and when(m[3])
                if at:
                    matched, named = matched + 1, named + (m[7] is not None)
                if self._near(at):
                    self._span(at)
            if self.lines == TRIED:
                self._known(matched, named)
            low = line.lower()
            if any(h in low for h in hints):
                self._line(line)
        self._known(matched, named)
        for line in reversed(ends):
            m = LINE.match(line)
            at = m and when(m[3])
            if self._near(at):
                self._span(at)
                break
        if self.first is None:
            raise LogError("Nothing in this log is from the last two years.")
        self._behind()
        return self

    def _known(self, matched, named):
        if not matched:
            raise LogError("This is not an access log from nginx or Apache. An access log has one line per visit.")
        if not named:
            raise LogError("This log does not say who visited. Turn on the format called combined, then send a newer log.")

    def _behind(self):
        # nobody passed: something hides the addresses
        self.hidden = not any(k[2] == REAL for k in self.days) and any(k[2] == FAKE for k in self.days)
        if self.hidden:
            for name in ("days", "pages"):
                out = Counter()
                for key, n in getattr(self, name).items():
                    out[(*key[:2], SAYS, *key[3:])] += n
                setattr(self, name, out)
