import calendar
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import date, timedelta
from zoneinfo import ZoneInfo

from django.db.models import Max, Min
from django.utils import timezone

from aisearch.sync import FIRST_DAY as AI_FIRST_DAY, TYPES as AI_TYPES
from tracker.models import GscSiteDay, GscTypeSiteDay, SyncRun

DAY = timedelta(days=1)
# Search Console days end here
GOOGLE_ZONE = ZoneInfo("America/Los_Angeles")
# clicks still arrive after midnight
SETTLE = timedelta(hours=12)
_held = ContextVar("held_days", default=None)


@dataclass(frozen=True)
class DateRange:
    start: date
    end: date

    @property
    def days(self):
        return (self.end - self.start).days + 1

    def __contains__(self, d):
        return self.start <= d <= self.end


@dataclass(frozen=True)
class Bucket:
    start: date
    end: date
    partial: bool = False


PRESETS = [
    {"id": "1d", "label": "1 day", "group": 1},
    {"id": "7d", "label": "7 days", "group": 1},
    {"id": "14d", "label": "14 days", "group": 1},
    {"id": "28d", "label": "28 days", "group": 1},
    {"id": "lw", "label": "Last Week", "group": 2},
    {"id": "tm", "label": "This Month", "group": 2},
    {"id": "lm", "label": "Last Month", "group": 2},
    {"id": "tq", "label": "This Quarter", "group": 3},
    {"id": "lq", "label": "Last Quarter", "group": 3},
    {"id": "ytd", "label": "Year to Date", "group": 3},
    {"id": "3m", "label": "3 months", "group": 4},
    {"id": "6m", "label": "6 months", "group": 4},
    {"id": "8m", "label": "8 months", "group": 4},
    {"id": "12m", "label": "12 months", "group": 4},
    {"id": "16m", "label": "16 months", "group": 4},
    {"id": "2y", "label": "2 years", "group": 5},
    {"id": "3y", "label": "3 years", "group": 5},
    {"id": "custom", "label": "Custom", "group": 5},
]
_DAYS = {"7d": 7, "14d": 14, "28d": 28}
_MONTHS = {"3m": 3, "6m": 6, "8m": 8, "12m": 12, "16m": 16, "2y": 24, "3y": 36}


def add_months(d, n):
    y, m = divmod(d.year * 12 + d.month - 1 + n, 12)
    m += 1
    return date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


def month_end(d):
    return date(d.year, d.month, calendar.monthrange(d.year, d.month)[1])


def short_date(d):
    return f"{d.day} {d:%b} {d.year}"


def preset_label(preset_id, through):
    if preset_id == "1d":
        return f"{through:%A} {through.day} {through:%b}"
    return next(p["label"] for p in PRESETS if p["id"] == preset_id)


def last_ended(moment):
    return (moment.astimezone(GOOGLE_ZONE) - SETTLE).date() - DAY


def _ai_span(rows, kind):
    # Google can skip days without AI answers
    runs = SyncRun.objects.filter(site_id__in=list(rows), source="gsc", dataset=kind, ok=True).order_by()
    read = {s: (a, b) for s, a, b in runs.values("site_id").annotate(a=Min("start_date"), b=Max("end_date"))
            .values_list("site_id", "a", "b") if a and b}
    web = GscSiteDay.objects.filter(site_id__in=list(read)).order_by().values("site_id")
    for sid, first, last in web.annotate(a=Min("date"), b=Max("date")).values_list("site_id", "a", "b"):
        a, b = max(first, read[sid][0], AI_FIRST_DAY), min(last, read[sid][1])
        if a <= b:
            rows[sid] = (min(a, rows[sid][0]), max(b, rows[sid][1]))


def _google_days(ids, search_type):
    if search_type == "web":
        qs, dataset = GscSiteDay.objects.all(), ""
    else:
        qs = GscTypeSiteDay.objects.filter(search_type=search_type)
        dataset = search_type if search_type in AI_TYPES else "types"
    fetched = dict(SyncRun.objects.filter(site_id__in=ids, source="gsc", dataset=dataset, ok=True).order_by()
                   .values("site_id").annotate(m=Max("started")).values_list("site_id", "m"))
    now = timezone.now()
    out = {}
    rows = qs.filter(site_id__in=ids).order_by().values("site_id").annotate(a=Min("date"), b=Max("date"))
    rows = {sid: (a, b) for sid, a, b in rows.values_list("site_id", "a", "b")}
    if search_type in AI_TYPES:
        _ai_span(rows, search_type)
    for sid, (first, last) in rows.items():
        through = max(first, min(last, last_ended(fetched.get(sid) or now)))
        out[sid] = (first, through, last if last > through else None)
    return out


# one answer asks for its days once
@contextmanager
def hold_days(fresh=False):
    token = _held.set(None if fresh else {} if _held.get() is None else _held.get())
    try:
        yield
    finally:
        _held.reset(token)


def once(key, find):
    held = _held.get()
    if held is None:
        return find()
    if key not in held:
        held[key] = find()
    return held[key]


# sites without data are left out
def google_days(site_ids, search_type="web"):
    held, ids = _held.get(), list(site_ids)
    if held is None:
        return _google_days(ids, search_type)
    new = [i for i in ids if ("own", i, search_type) not in held]
    if new:
        found = _google_days(new, search_type)
        held.update({("own", i, search_type): found.get(i) for i in new})
    return {i: d for i in ids if (d := held["own", i, search_type])}


def own_days(site, search_type="web"):
    return google_days([site.pk], search_type).get(site.pk, (None, None, None))


def data_bounds(site, search_type="web"):
    first, through, _ = own_days(site, search_type)
    return first, through or timezone.localdate() - timedelta(days=3)


def unfinished_day(site, search_type="web"):
    return own_days(site, search_type)[2]


def last_full_day(site):
    return own_days(site)[1]


def preset_range(preset_id, through):
    t = through
    if preset_id == "1d":
        return DateRange(t, t)
    if preset_id in _DAYS:
        return DateRange(t - timedelta(days=_DAYS[preset_id] - 1), t)
    if preset_id == "lw":
        sunday = t - timedelta(days=(t.weekday() + 1) % 7)
        return DateRange(sunday - timedelta(days=6), sunday)
    if preset_id == "tm":
        return DateRange(t.replace(day=1), t)
    if preset_id == "lm":
        last = t.replace(day=1) - DAY
        return DateRange(last.replace(day=1), last)
    qstart = date(t.year, 3 * ((t.month - 1) // 3) + 1, 1)
    if preset_id == "tq":
        return DateRange(qstart, t)
    if preset_id == "lq":
        return DateRange(add_months(qstart, -3), qstart - DAY)
    if preset_id == "ytd":
        return DateRange(date(t.year, 1, 1), t)
    if preset_id in _MONTHS:
        return DateRange(add_months(t, -_MONTHS[preset_id]) + DAY, t)
    raise ValueError(f"no fixed range for {preset_id}")


def range_floor(earliest, through):
    floor = add_months(through, -36)
    return min(floor, earliest) if earliest else floor


def _floored(d, floor):
    return d if floor is None or d >= floor else floor


def resolve_range(state, through, floor=None):
    if state.range_id == "custom" and state.start and state.end:
        a, b = sorted((_floored(state.start, floor), _floored(state.end, floor)))
        b = min(b, through)
        return DateRange(min(a, b), b)
    return preset_range(state.range_id if state.range_id != "custom" else "28d", through)


def allowed_granularities(rng):
    n = rng.days
    if n <= 21:
        return ["day"]
    if n < 28:
        return ["day", "week"]
    return ["day", "week", "month"]


def default_granularity(rng):
    return "day" if rng.days <= 90 else "week"


def resolve_granularity(state, rng):
    g = state.granularity
    return g if g in allowed_granularities(rng) else default_granularity(rng)


def custom_compare(state, floor=None):
    if not (state.cstart and state.cend):
        return None
    a, b = sorted((_floored(state.cstart, floor), _floored(state.cend, floor)))
    return DateRange(a, b)


def compare_shift(state, rng, comp=None):
    mode = state.compare
    if mode == "prev":
        n = timedelta(days=rng.days)
        return lambda d: d - n
    if mode == "pm":
        # fixed offset, no repeated days
        off = rng.start - add_months(rng.start, -1)
        return lambda d: d - off
    if mode == "yoy":
        if state.match_weekdays:
            return lambda d: d - timedelta(days=364)
        return lambda d: add_months(d, -12)
    if mode == "custom" and state.cstart and state.cend:
        start = comp.start if comp else min(state.cstart, state.cend)
        off = start - rng.start
        return lambda d: d + off
    return None


def comparison_range(state, rng, raw=None, floor=None):
    if state.compare == "custom":
        c = custom_compare(state, floor)
        if c is None:
            return None
        # match the added days
        lead = (raw.start - rng.start) if raw else timedelta(0)
        return DateRange(c.start - lead, c.end)
    shift = compare_shift(state, rng)
    if shift is None:
        return None
    return DateRange(shift(rng.start), shift(rng.end))


def make_buckets(rng, granularity):
    out = []
    d = rng.start
    while d <= rng.end:
        if granularity == "week":
            e = d + timedelta(days=6 - d.weekday())
            partial = d.weekday() != 0
        elif granularity == "month":
            e = month_end(d)
            partial = d.day != 1
        else:
            e, partial = d, False
        if e > rng.end:
            e, partial = rng.end, True
        out.append(Bucket(d, e, partial))
        d = e + DAY
    return out


def compare_buckets(buckets, shift, crange):
    if shift is None or crange is None:
        return None
    out = []
    for b in buckets:
        a, e = max(shift(b.start), crange.start), min(shift(b.end), crange.end)
        out.append(DateRange(a, e) if a <= e else None)
    return out
