from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta

from django.db.models import Max, Q

from .analytics.dates import last_full_day
from .models import BingQueryWeek, GscQueryDay

YEAR = timedelta(days=364)  # 52 weeks keeps weekdays aligned


@dataclass
class Window:
    start: date
    weeks: int

    @property
    def end(self):
        return self.start + timedelta(days=7 * self.weeks - 1)

    def bucket(self, d):
        i = (d - self.start).days // 7
        return i if 0 <= i < self.weeks else None

    def bucket_range(self, i):
        a = self.start + timedelta(days=7 * i)
        return a, a + timedelta(days=6)

    def last_year(self):
        return Window(self.start - YEAR, self.weeks)


@dataclass
class Stat:
    clicks: int = 0
    impressions: int = 0
    pw: float = 0.0

    def add(self, c, i, p):
        self.clicks += c
        self.impressions += i
        self.pw += p * i

    @property
    def position(self):
        return self.pw / self.impressions if self.impressions else None


SOURCES = {
    "google": {"query": GscQueryDay, "date": "date"},
    "bing": {"query": BingQueryWeek, "date": "week"},
}


def latest(site, source):
    cfg = SOURCES[source]
    last = cfg["query"].objects.filter(site=site).aggregate(m=Max(cfg["date"]))["m"]
    full = last_full_day(site) if source == "google" else None
    return min(last, full) if last and full else last


def window(site, source, weeks):
    last = latest(site, source)
    if last is None:
        return None
    if source == "bing":
        return Window(last - timedelta(days=7 * (weeks - 1) + 3), weeks)
    return Window(last - timedelta(days=7 * weeks - 1), weeks)


def _qs(site, source, a, b, qfilter):
    cfg = SOURCES[source]
    qs = cfg["query"].objects.filter(site=site, **{f"{cfg['date']}__range": (a, b)})
    return qs.filter(qfilter) if qfilter is not None else qs


def _weekly(site, source, win, qfilter):
    """query -> list of Stat per week bucket."""
    cfg = SOURCES[source]
    out = defaultdict(lambda: [None] * win.weeks)
    for q, d, c, i, p in _qs(site, source, win.start, win.end, qfilter).values_list(
        "query", cfg["date"], "clicks", "impressions", "position"
    ):
        b = win.bucket(d)
        if b is None:
            continue
        cell = out[q][b]
        if cell is None:
            cell = out[q][b] = Stat()
        cell.add(c, i, p)
    return out


def keyword_history(site, source, query):
    cfg = SOURCES[source]
    last = latest(site, source)
    if last is None:
        return None
    first = cfg["query"].objects.filter(site=site).order_by(cfg["date"]).values_list(cfg["date"], flat=True).first()
    weeks = max(1, ((last - first).days // 7) + 1)
    weeks = min(weeks, 70)
    win = window(site, source, weeks)
    w = _weekly(site, source, win, Q(query=query)).get(query, [None] * win.weeks)
    prev = _weekly(site, source, win.last_year(), Q(query=query)).get(query, [None] * win.weeks)
    labels = [win.bucket_range(i)[0] for i in range(win.weeks)]
    return {"window": win, "labels": labels, "cur": w, "prev": prev}
