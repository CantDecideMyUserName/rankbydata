from dataclasses import dataclass, field
from datetime import date
from typing import Callable

from aisearch.sync import FIRST_DAY as AI_FIRST_DAY, TYPES as AI_TYPES
from tracker.models import Site

from .dates import (
    Bucket, DateRange, allowed_granularities, compare_buckets, comparison_range, compare_shift, custom_compare,
    data_bounds, make_buckets, range_floor, resolve_granularity, resolve_range, short_date,
)
from .filters import CompiledFilters, compile_filters
from .state import ViewState


@dataclass
class Context:
    site: Site
    user: object | None
    state: ViewState
    through: date
    earliest: date | None
    range: DateRange
    granularity: str
    granularities: list[str]
    compare: DateRange | None
    shift: Callable[[date], date] | None
    buckets: list[Bucket]
    filters: CompiledFilters
    warnings: list[str]
    floor: date | None = None
    # why the asked comparison is off
    short: str | None = None
    memo: dict = field(default_factory=dict)

    @property
    def prev_buckets(self):
        return compare_buckets(self.buckets, self.shift, self.compare)


def too_early(day):
    return f"The comparison period starts before the first day of data ({short_date(day)})."


def comparable(comp, rng, earliest):
    # no percent when days are missing
    if comp is None:
        return None
    return bool(earliest and earliest <= min(comp.start, rng.start))


def build_context(site, state, user=None, bounds=None, compile=None):
    earliest, through = bounds(site, state) if bounds else data_bounds(site, state.search_type)
    floor = range_floor(earliest, through)
    rng = resolve_range(state, through, floor)
    granularities = allowed_granularities(rng)
    # grouping never moves the dates
    g = resolve_granularity(state, rng)
    comp = comparison_range(state, rng, floor=floor)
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
        warnings.append(too_early(earliest))
    user_cmp = custom_compare(state, floor) if state.compare == "custom" else None
    if user_cmp:
        if user_cmp.start <= rng.end and user_cmp.end >= rng.start:
            warnings.append("The comparison period overlaps the selected range.")
        if user_cmp.days != rng.days:
            warnings.append("The comparison period is not the same length as the selected range.")
    short = None
    if state.search_type in AI_TYPES and comparable(comp, rng, earliest) is False:
        # half a period fakes a rise
        comp, shift, short = None, None, too_early(earliest or AI_FIRST_DAY)
    if compile:
        filters = compile(site, state.filters, user, rng)
    else:
        filters = compile_filters(site, state.filters, user, rng, search_type=state.search_type)
    warnings += filters.warnings
    return Context(
        site=site, user=user, state=state, through=through, earliest=earliest, range=rng, granularity=g,
        granularities=granularities, compare=comp, shift=shift, buckets=make_buckets(rng, g), filters=filters,
        warnings=warnings, floor=floor, short=short,
    )
