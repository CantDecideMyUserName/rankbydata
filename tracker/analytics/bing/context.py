from datetime import timedelta

from django.db.models import Max, Min
from django.utils import timezone

from tracker.analytics.context import Context
from tracker.analytics.dates import (
    DAY, Bucket, DateRange, allowed_granularities, comparison_range, compare_shift, custom_compare,
    default_granularity, make_buckets, range_floor, resolve_range, short_date,
)
from tracker.models import BingPageWeek, BingQueryWeek, BingSiteDay

from .data import TOP_WARNING, capped
from .filters import compile_filters

FRIDAY = 4
SHORT_WEEK = "Bing gives queries and pages by week, so tables show a full week."


def data_bounds(site):
    firsts, lasts = [], []
    for model, col in ((BingSiteDay, "date"), (BingQueryWeek, "week"), (BingPageWeek, "week")):
        agg = model.objects.filter(site=site).aggregate(a=Min(col), b=Max(col))
        firsts.append(agg["a"])
        lasts.append(agg["b"])
    firsts = [d for d in firsts if d]
    lasts = [d for d in lasts if d]
    # page stats lag query stats
    through = min(lasts) if lasts else timezone.localdate() - timedelta(days=3)
    return (min(firsts) if firsts else None), through


def filtered(state):
    return bool(state.filters)


def granularities(rng, weekly):
    if not weekly:
        return allowed_granularities(rng)
    return ["week"] if rng.days < 28 else ["week", "month"]


def resolve_granularity(state, rng, weekly):
    allowed = granularities(rng, weekly)
    if state.granularity in allowed:
        return state.granularity
    return "week" if weekly else default_granularity(rng)


def snap(rng, weekly):
    if not weekly:
        return rng
    # whole weeks ending on end
    n = -(-rng.days // 7) * 7
    return DateRange(rng.end - timedelta(days=n - 1), rng.end)


def week_buckets(rng):
    out = []
    end = rng.end
    while end >= rng.start:
        start = max(end - timedelta(days=6), rng.start)
        out.append(Bucket(start, end, (end - start).days < 6))
        end = start - DAY
    return out[::-1]


def buckets(rng, g):
    return week_buckets(rng) if g == "week" else make_buckets(rng, g)


def fridays(rng):
    first = rng.start + timedelta(days=(FRIDAY - rng.start.weekday()) % 7)
    return 0 if first > rng.end else (rng.end - first).days // 7 + 1


def whole_weeks(rng):
    # same Fridays as rng, 7n days long
    n = max(1, fridays(rng))
    return DateRange(rng.end - timedelta(days=7 * n - 1), rng.end)


def build_context(site, state, user=None, bounds=None):
    earliest, through = bounds(site, state) if bounds else data_bounds(site)
    floor = range_floor(earliest, through)
    raw = resolve_range(state, through, floor)
    weekly = filtered(state)
    allowed = granularities(raw, weekly)
    g = resolve_granularity(state, raw, weekly)
    rng = snap(raw, weekly)
    comp = comparison_range(state, rng, raw, floor)
    shift = compare_shift(state, rng, comp)
    warnings = list(state.warnings)
    picked = [d for d in (state.start, state.end) if d] if state.range_id == "custom" else []
    if state.compare == "custom":
        picked += [d for d in (state.cstart, state.cend) if d]
    if any(d < floor for d in picked):
        warnings.append(f"Dates before {short_date(floor)} are not available. Showing from {short_date(floor)}.")
    if earliest and rng.start < earliest:
        warnings.append(f"Data starts on {short_date(earliest)}. Earlier days have no data.")
    if comp and earliest and comp.start < earliest and not rng.start < earliest:
        warnings.append(f"The comparison period starts before the first day of data ({short_date(earliest)}).")
    user_cmp = custom_compare(state, floor) if state.compare == "custom" else None
    if user_cmp:
        if user_cmp.start <= raw.end and user_cmp.end >= raw.start:
            warnings.append("The comparison period overlaps the selected range.")
        if user_cmp.days != raw.days:
            warnings.append("The comparison period is not the same length as the selected range.")
    wk = whole_weeks(rng)
    wcomp = comparison_range(state, wk, raw, floor)
    if raw.days < 7:
        warnings.append(SHORT_WEEK)
    stamp = f"{through}:{earliest}"
    filters = compile_filters(site, state.filters, user, rng, stamp=stamp)
    warnings += [w for w in filters.warnings if w not in warnings]
    if capped(site, [r for r in (rng, comp, wk, wcomp) if r]):
        warnings.append(TOP_WARNING)
    ctx = Context(site=site, user=user, state=state, through=through, earliest=earliest, range=rng, granularity=g,
                  granularities=allowed, compare=comp, shift=shift, buckets=buckets(rng, g), filters=filters,
                  warnings=warnings, floor=floor)
    ctx.memo["stamp"] = stamp
    ctx.memo["raw"] = raw
    ctx.memo["weekly"] = (wk, wcomp, compare_shift(state, wk, wcomp) if wcomp else None)
    return ctx
