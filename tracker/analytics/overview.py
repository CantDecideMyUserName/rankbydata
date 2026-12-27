import hashlib
import json
import re
from collections import defaultdict
from contextlib import nullcontext
from dataclasses import dataclass, replace
from datetime import timedelta
from types import SimpleNamespace
from urllib.parse import quote, urlencode

from django.core.cache import cache
from django.db.models import F, FloatField, Max, Min, Q, Sum
from django.http import QueryDict
from django.urls import reverse
from django.utils import timezone

from aisearch.sync import TYPES as AI_TYPES
from moved.join import versions
from score import store as score
from tracker import access, registry
from tracker.models import (
    PORTFOLIO_COLORS, BingPageWeek, BingQueryWeek, BingSiteDay, Ga4CountryDay, Ga4DeviceDay, Ga4EventDay,
    Ga4SiteDay, Ga4SourceDay, GscCountryDay, GscSiteDay, GscTypeSiteDay, Portfolio, SavedFilter, SiteMigration,
    SyncRun, UserSitePref,
)
from tracker.sources import ga4 as ga4src, offline

from . import context as gcontext, dates as D, indexing as idx, sections as gsec, state as gstate
from .bing import context as bctx, sections as bsec
from .context import Context
from .countries import DEVICE_LABELS, country_info
from .data import add_into
from .errors import StateError
from .filters import OP_LABELS, brand_predicate, rule_predicate
from .ga4 import data as gadata, filters as gafilters, sections as gasec, state as gastate
from .sources import AI_GONE
from .state import ViewState

SORTS = ("az", "total", "growth", "growth_pct")
SORT_LABELS = {"az": "A to Z", "total": "Total", "growth": "Growth", "growth_pct": "Growth %"}
VIEW_DIMS = {"google": ("query", "page", "country", "device", "brand", "pos", "preset", "saved"),
             "bing": ("query", "page", "brand", "pos", "preset", "saved"),
             "ga4": ("page", "country", "device", "source", "event", "preset", "saved")}
SITE_ONLY_DIMS = ("cluster", "group", "priority")
SITE_ONLY = "Topics, sections and Priority Pages work on one site only. Filter ignored."
SAVED_SITE_ONLY = "Saved filters for one site work on that site only. Filter ignored."
CHART_METRICS = {"google": gstate.METRICS, "bing": gstate.METRICS, "ga4": gastate.CHART_METRICS}
DEFAULT_METRICS = {"google": ("clicks",), "bing": ("clicks",), "ga4": ("sessions",)}
ADDITIVE = frozenset(("clicks", "impressions", "sessions", "engaged", "key_events", "revenue"))
TTL = 600
EMPTY = "Add sites to this portfolio."
CURRENCY = "Revenue adds up different currencies."
# expected offline
QUIET = frozenset((gasec.TOTALS_FAIL,))
ONE_DAY = timedelta(days=1)
# these end on the newest day
ROLLING = frozenset(("1d", "7d", "14d", "28d", "3m", "6m", "8m", "12m", "16m", "2y", "3y"))


def _engine(source):
    from tracker.api import engine

    return engine.load(source)


def _iso(d):
    return d.isoformat() if d else None


def _add(items, text):
    if text not in items:
        items.append(text)


def _getlist(qd, key):
    if hasattr(qd, "getlist"):
        return qd.getlist(key)
    v = qd.get(key)
    if v is None:
        return []
    return list(v) if isinstance(v, (list, tuple)) else [v]


@dataclass(frozen=True)
class OverviewState:
    source: str = "google"
    view: ViewState = ViewState()
    sort: str = "az"
    hidden: bool = False
    split: str | None = None
    warnings: tuple[str, ...] = ()


def parse_overview(qd, user, multi_metric=False):
    warnings = []
    source = (qd.get("source") or "google").strip()
    if source not in registry.SOURCES:
        warnings.append(f"Unknown source {source}. Showing Google.")
        source = "google"
    eng = _engine(source)
    keep = []
    for raw in _getlist(qd, "f"):
        f = eng.state.parse_filter(raw)
        if f is None:
            keep.append(raw)
            continue
        if f.dim in SITE_ONLY_DIMS:
            _add(warnings, SITE_ONLY)
            continue
        if f.dim not in VIEW_DIMS[source]:
            _add(warnings, f"Filter ignored: {_label(source, f, user)}")
            continue
        if f.dim == "saved" and user is not None:
            sf = SavedFilter.objects.filter(pk=int(f.value), user=user).first()
            if sf is not None and sf.site_id is not None:
                _add(warnings, SAVED_SITE_ONLY)
                continue
        keep.append(raw)
    q = QueryDict(mutable=True)
    for key in qd:
        if key != "f":
            q.setlist(key, _getlist(qd, key))
    q.setlist("f", keep)
    view = eng.state.parse_state(q)
    allowed = CHART_METRICS[source]
    ms = [m for m in view.metrics if m in allowed] or list(DEFAULT_METRICS[source])
    view = replace(view, metrics=tuple(ms if multi_metric else ms[:1]))

    sort, hidden, split = "az", False, None
    if multi_metric:
        v = (qd.get("view") or "all").strip()
        if v != "all":
            if v in allowed:
                split = v
            else:
                warnings.append(f"Unknown view {v}. Showing Cumulative.")
    else:
        sort = (qd.get("sort") or "az").strip()
        if sort not in SORTS:
            warnings.append(f"Unknown sort {sort}. Sorting A to Z.")
            sort = "az"
        hidden = qd.get("hidden") == "1"
    return OverviewState(source=source, view=view, sort=sort, hidden=hidden, split=split, warnings=tuple(warnings))


def _canon_view(state, frame):
    view = state.view
    if frame is None:
        return view
    raw = frame.memo.get("raw") or D.resolve_range(view, frame.through, frame.floor)
    if state.source == "bing":
        default = bctx.resolve_granularity(replace(view, granularity=None), raw, bctx.filtered(view))
    else:
        default = D.default_granularity(raw)
    return replace(view, granularity=None if frame.granularity == default else frame.granularity, warnings=())


def overview_query(state, frame=None):
    eng = _engine(state.source)
    head = [("source", state.source)] if state.source != "google" else []
    tail = []
    if state.sort != "az":
        tail.append(("sort", state.sort))
    if state.hidden:
        tail.append(("hidden", "1"))
    if state.split:
        tail.append(("view", state.split))
    parts = [urlencode(head, quote_via=quote), eng.state.state_to_query(_canon_view(state, frame)),
             urlencode(tail, quote_via=quote)]
    return "&".join(p for p in parts if p)


def site_query(state, frame=None):
    return _engine(state.source).state.state_to_query(_canon_view(state, frame))


def default_through(source):
    return timezone.localdate() - timedelta(days=2 if source == "ga4" else 3)


def site_bounds(source, view, sites):
    ids = [s.pk for s in sites]
    out = {}
    if not ids:
        return out

    def grouped(qs, col):
        return qs.filter(site_id__in=ids).order_by().values("site_id").annotate(a=Min(col), b=Max(col)).values_list(
            "site_id", "a", "b")

    if source == "google":
        for sid, (a, b, _) in D.google_days(ids, view.search_type).items():
            out[sid] = (a, b)
    elif source == "bing":
        firsts, lasts = defaultdict(list), defaultdict(list)
        for model, col in ((BingSiteDay, "date"), (BingQueryWeek, "week"), (BingPageWeek, "week")):
            for sid, a, b in grouped(model.objects.all(), col):
                firsts[sid].append(a)
                lasts[sid].append(b)
        for sid in firsts:
            out[sid] = (min(firsts[sid]), min(lasts[sid]))
    else:
        rows = {sid: (a, b) for sid, a, b in grouped(Ga4SiteDay.objects.all(), "date")}
        rest = [i for i in ids if i not in rows]
        if rest:
            for sid, a, b in Ga4SourceDay.objects.filter(site_id__in=rest).order_by().values("site_id").annotate(
                    a=Min("date"), b=Max("date")).values_list("site_id", "a", "b"):
                rows[sid] = (a, b)
        for sid, (a, b) in rows.items():
            out[sid] = (a, max(a, b - ONE_DAY))
    return out


def unfinished_days(state, sites):
    if state.source != "google":
        return {}
    return {sid: d for sid, (_, _, d) in D.google_days([s.pk for s in sites], state.view.search_type).items()}


def _common(source, bounds):
    if not bounds:
        return None, default_through(source)
    firsts = [a for a, _ in bounds.values() if a]
    return (min(firsts) if firsts else None), max(b for _, b in bounds.values())


def _date_warnings(state, rng, raw, comp, earliest, floor):
    out = []
    picked = [d for d in (state.start, state.end) if d] if state.range_id == "custom" else []
    if state.compare == "custom":
        picked += [d for d in (state.cstart, state.cend) if d]
    if any(d < floor for d in picked):
        out.append(f"Dates before {D.short_date(floor)} are not available. Showing from {D.short_date(floor)}.")
    if earliest and rng.start < earliest:
        out.append(f"Data starts on {D.short_date(earliest)}. Earlier days have no data.")
    if comp and earliest and comp.start < earliest and not rng.start < earliest:
        out.append(f"The comparison period starts before the first day of data ({D.short_date(earliest)}).")
    user_cmp = D.custom_compare(state, floor) if state.compare == "custom" else None
    if user_cmp:
        if user_cmp.start <= raw.end and user_cmp.end >= raw.start:
            out.append("The comparison period overlaps the selected range.")
        if user_cmp.days != raw.days:
            out.append("The comparison period is not the same length as the selected range.")
    return out


def build_frame(source, view, earliest, through):
    if source != "bing":
        ctx = gcontext.build_context(None, view, None, bounds=lambda s, st: (earliest, through),
                                     compile=lambda *a: SimpleNamespace(warnings=[]))
        ctx.memo["raw"] = D.resolve_range(view, through, ctx.floor)
        return ctx
    # Bing date rules, no site
    floor = D.range_floor(earliest, through)
    raw = D.resolve_range(view, through, floor)
    weekly = bctx.filtered(view)
    g = bctx.resolve_granularity(view, raw, weekly)
    rng = bctx.snap(raw, weekly)
    comp = D.comparison_range(view, rng, raw, floor)
    shift = D.compare_shift(view, rng, comp)
    warnings = list(view.warnings) + _date_warnings(view, rng, raw, comp, earliest, floor)
    ctx = Context(site=None, user=None, state=view, through=through, earliest=earliest, range=rng, granularity=g,
                  granularities=bctx.granularities(raw, weekly), compare=comp, shift=shift,
                  buckets=bctx.buckets(rng, g), filters=None, warnings=warnings, floor=floor)
    ctx.memo["raw"] = raw
    return ctx


def _rolls(view):
    return view.range_id in ROLLING or (view.range_id == "custom" and not (view.start and view.end))


def own_frames(state, frame, bounds):
    # same length, own last day
    if not _rolls(state.view):
        return {}
    ends = {b for _, b in bounds.values() if b != frame.through}
    frames = {b: build_frame(state.source, state.view, frame.earliest, b) for b in ends}
    return {sid: frames[b] for sid, (_, b) in bounds.items() if b in frames}


def _cut(r, end):
    return r if r is None or end is None or r.end <= end else D.DateRange(r.start, end)


def clipped(frame, end):
    # equal days in both periods
    if end is None or end >= frame.range.end:
        return frame
    comp = _cut(frame.compare, frame.shift(end)) if frame.compare is not None else None
    bks = [None if b.start > end else b if b.end <= end else D.Bucket(b.start, end, True) for b in frame.buckets]
    prev = None
    if comp is not None:
        prev = [_cut(b, comp.end) if b is not None and b.start <= comp.end else None for b in frame.prev_buckets]
    return SimpleNamespace(range=_cut(frame.range, end), compare=comp, buckets=bks, prev_buckets=prev,
                           granularity=frame.granularity, through=frame.through, state=frame.state, short=frame.short)


def range_info(frame):
    r = frame.range
    return {"start": _iso(r.start), "end": _iso(r.end), "days": r.days, "granularity": frame.granularity}


def compare_info(frame):
    c = frame.compare
    if c is None:
        return None
    return {"mode": frame.state.compare, "start": _iso(c.start), "end": _iso(c.end), "days": c.days}


def bucket_json(frame):
    return [{"start": _iso(b.start), "end": _iso(b.end), "partial": b.partial} for b in frame.buckets]


def prev_bucket_json(frame):
    pbs = frame.prev_buckets
    if pbs is None:
        return None
    return [{"start": _iso(b.start), "end": _iso(b.end)} if b else {"start": None, "end": None} for b in pbs]


def _label(source, f, user):
    try:
        return _engine(source).filters.filter_label(None, f, user)
    except Exception:  # noqa: BLE001
        return f.raw


def _filter_error(source, f, user, depth=0):
    if f.dim in ("query", "page", "source") and f.op in ("regex", "not_regex"):
        dim = f.dim if source != "ga4" else "query"
        label = _label(source, f, user) if source == "ga4" else f"{f.dim.title()} {OP_LABELS.get(f.op, f.op)}"
        try:
            rule_predicate(dim, f.op, f.value)
        except re.error as e:
            return f"{label}: {e}"
    if f.dim == "saved" and not depth:
        sf = None
        if user is not None and getattr(user, "is_authenticated", False):
            sf = SavedFilter.objects.filter(pk=int(f.value), user=user, site__isnull=True).first()
        if sf is None:
            return "Saved filter not found."
        eng = _engine(source)
        for raw in QueryDict(sf.params).getlist("f"):
            x = eng.state.parse_filter(raw)
            if x is not None and x.dim != "saved":
                err = _filter_error(source, x, user, depth + 1)
                if err:
                    return err
    return None


CHIP_LEVELS = {"page": "page", "country": "country", "device": "device", "source": "source", "event": "event"}


def chips(state, user):
    out = []
    for f in state.view.filters:
        level = "page" if state.source == "ga4" and f.dim == "saved" else CHIP_LEVELS.get(f.dim, "query")
        out.append({"f": f.raw, "label": _label(state.source, f, user), "level": level, "priority": False,
                    "error": _filter_error(state.source, f, user)})
    return out


def check_filters(state, user):
    for chip in chips(state, user):
        if chip["error"]:
            raise StateError(chip["error"], raw=chip["f"])


def _expanded(state, user):
    out = []
    eng = _engine(state.source)
    for f in state.view.filters:
        if f.dim != "saved":
            out.append(f)
            continue
        sf = SavedFilter.objects.filter(pk=int(f.value), user=user).first() if user is not None else None
        if sf is not None:
            out += [x for x in (eng.state.parse_filter(r) for r in QueryDict(sf.params).getlist("f")) if x]
    return out


def _saved_material(state, user):
    ids = [int(f.value) for f in state.view.filters if f.dim == "saved"]
    if not ids:
        return None
    rows = SavedFilter.objects.filter(pk__in=ids).order_by("pk").values_list("pk", "user_id", "site_id", "params")
    return [getattr(user, "pk", None), list(rows)]


def _digest(obj):
    return hashlib.sha1(json.dumps(obj, sort_keys=True, default=str).encode()).hexdigest()


def _stamps(sites):
    ids = [s.pk for s in sites]
    rows = SyncRun.objects.filter(site_id__in=ids, ok=True).order_by().values("site_id").annotate(
        m=Max("finished")).values_list("site_id", "m")
    moved = versions(ids)
    out = {sid: m.timestamp() if m else 0 for sid, m in rows}
    return {sid: [out.get(sid, 0), moved.get(sid)] for sid in ids}


def _span_q(frame, col="date"):
    cur, cmp = frame.range, frame.compare
    if cmp is None:
        return Q(**{f"{col}__gte": cur.start, f"{col}__lte": cur.end})
    if cmp.end >= cur.start - ONE_DAY and cmp.start <= cur.end + ONE_DAY:
        return Q(**{f"{col}__gte": min(cur.start, cmp.start), f"{col}__lte": max(cur.end, cmp.end)})
    return Q(**{f"{col}__gte": cur.start, f"{col}__lte": cur.end}) | Q(**{f"{col}__gte": cmp.start,
                                                                          f"{col}__lte": cmp.end})


def _with_ga4_days(ids):
    return set(Ga4SiteDay.objects.filter(site_id__in=ids).order_by().values_list("site_id", flat=True).distinct())


def _has_data(source, view, frame, sites):
    ids = [s.pk for s in sites]
    if not ids:
        return set()
    if source == "google":
        if view.search_type == "web":
            qs = GscSiteDay.objects.filter(impressions__gt=0)
        else:
            qs = GscTypeSiteDay.objects.filter(search_type=view.search_type, impressions__gt=0)
    elif source == "bing":
        qs = BingSiteDay.objects.filter(impressions__gt=0)
    else:
        found = set(Ga4SiteDay.objects.filter(site_id__in=ids, sessions__gt=0).filter(_span_q(frame)).order_by()
                    .values_list("site_id", flat=True).distinct())
        stored = _with_ga4_days(ids)
        rest = [i for i in ids if i not in stored]
        if rest:
            found |= set(Ga4SourceDay.objects.filter(site_id__in=rest, sessions__gt=0).filter(_span_q(frame))
                         .order_by().values_list("site_id", flat=True).distinct())
        return found
    return set(qs.filter(site_id__in=ids).filter(_span_q(frame)).order_by().values_list("site_id", flat=True)
               .distinct())


def _metrics_of(source, agg):
    if source == "ga4":
        return gasec.metrics_of("main", agg)
    return gsec.metrics_of(agg)


def _change(source, cur, prev, metric):
    if source == "ga4":
        return gasec.change(cur, prev, metric)
    return gsec.change(cur, prev, metric)


def _zero(source, frame):
    n = len(frame.buckets)
    ms = CHART_METRICS[source]
    cur_t = _metrics_of(source, None)
    totals = {"cur": cur_t, "prev": None, "change": None}
    series = {"cur": {m: [0 if m in ADDITIVE else None] * n for m in ms}, "prev": None}
    if frame.compare is not None:
        totals["prev"] = _metrics_of(source, None)
        totals["change"] = {m: _change(source, cur_t[m], totals["prev"][m], m) for m in ms}
        series["prev"] = {m: list(v) for m, v in series["cur"].items()}
    return totals, series


def _numbers(totals=None, series=None, has_data=False, live=False, unavailable=None, warnings=(), through=None,
             connected=True):
    return {"connected": connected, "has_data": has_data, "live": live, "unavailable": unavailable,
            "warnings": list(warnings), "totals": totals, "series": series, "through": _iso(through),
            "comparable": None}


def _not_connected(source):
    label = registry.LABELS[source]
    return _numbers(connected=False,
                    unavailable={"code": "not_connected", "message": f"{label} is not connected for this site."})


def _google_days(frame, view, ids):
    if view.search_type == "web":
        qs = GscSiteDay.objects.filter(site_id__in=ids)
    else:
        qs = GscTypeSiteDay.objects.filter(site_id__in=ids, search_type=view.search_type)
    per = defaultdict(dict)
    rows = qs.filter(_span_q(frame)).order_by().values_list("site_id", "date", "clicks", "impressions", "position")
    for sid, d, c, i, p in rows.iterator(chunk_size=20000):
        if p is None:
            add_into(per[sid], d, c, i, 0.0, 0)
        else:
            add_into(per[sid], d, c, i, p * i, i)
    return per


def _google_fast(frame, days):
    # same steps as sections.chart
    dates = set(days)
    cur_t = gsec._sum_days(days, frame.range.start, frame.range.end)
    totals = {"cur": gsec.metrics_of(cur_t), "prev": None, "change": None}
    series = {"cur": gsec._series(gsec._bucket_aggs(days, dates, frame.buckets)), "prev": None}
    if frame.compare is not None:
        series["prev"] = gsec._series(gsec._bucket_aggs(days, dates, frame.prev_buckets))
        prev_m = gsec.metrics_of(gsec._sum_days(days, frame.compare.start, frame.compare.end))
        totals["prev"] = prev_m
        totals["change"] = {m: gsec.change(totals["cur"][m], prev_m[m], m) for m in gstate.METRICS}
    return totals, series


def _bing_rows(frame, ids):
    days, pos = defaultdict(dict), defaultdict(dict)
    for sid, d, c, i in (BingSiteDay.objects.filter(site_id__in=ids).filter(_span_q(frame)).order_by()
                         .values_list("site_id", "date", "clicks", "impressions").iterator(chunk_size=20000)):
        add_into(days[sid], d, c, i, 0.0, 0)
    weeks = (BingPageWeek.objects.filter(site_id__in=ids).filter(_span_q(frame, "week")).order_by()
             .values_list("site_id", "week").annotate(
                 pw=Sum(F("position") * F("impressions"), output_field=FloatField()),
                 pi=Sum("impressions", filter=Q(position__gt=0))))
    for sid, w, pw, pi in weeks.iterator(chunk_size=20000):
        add_into(pos[sid], w, 0, 0, pw or 0.0, pi or 0)
    return days, pos


def _bing_fast(frame, days, pos):
    # same steps as bing chart, site_day
    have_days, weeks = set(days), set(pos)

    def agg(r, with_pos):
        ds = bsec._in(have_days, r.start, r.end)
        if not ds:
            return None
        a = bsec._sum(days, ds) or [0, 0, 0.0, 0]
        if with_pos:
            p = bsec._sum(pos, bsec._in(weeks, r.start, r.end))
            if p:
                a[2], a[3] = p[2], p[3]
        return a

    daily = frame.granularity == "day"
    cur_m = gsec.metrics_of(agg(frame.range, True))
    totals = {"cur": cur_m, "prev": None, "change": None}
    series = {"cur": bsec._series([agg(b, not daily) if b else None for b in frame.buckets]), "prev": None}
    if frame.compare is not None:
        series["prev"] = bsec._series([agg(b, not daily) if b else None for b in frame.prev_buckets])
        prev_m = gsec.metrics_of(agg(frame.compare, True))
        totals["prev"] = prev_m
        totals["change"] = {m: gsec.change(cur_m[m], prev_m[m], m) for m in gstate.METRICS}
    return totals, series


def _ga4_days(frame, ids, bounds):
    periods = [frame.range] + ([frame.compare] if frame.compare is not None else [])
    per = defaultdict(dict)
    rows = (Ga4SiteDay.objects.filter(site_id__in=ids).filter(_span_q(frame)).order_by()
            .values_list("site_id", "date", "sessions", "engaged", "key_events", "revenue", "users"))
    for sid, d, *vals in rows.iterator(chunk_size=20000):
        own = bounds.get(sid)
        # newest day may still be filling
        if own and d > own[1]:
            continue
        if any(p.start <= d <= p.end for p in periods):
            per[sid][d] = [*vals, 1]
    return per


def _ga4_cached_totals(site, periods):
    # engine's _live_totals, cache only
    try:
        with offline.no_live():
            payload = ga4src.live_report(site, [(p.start, p.end) for p in periods], [], gadata.GA4_MAIN, None)
    except ga4src.LiveError:
        return None
    names = list(ga4src.RANGE_NAMES[:len(periods)])
    out = [[0, 0, 0, 0, 0, 1] for _ in periods]
    for row in payload.get("rows", []):
        out[names.index(row["r"]) if row["r"] in names else 0] = [*row["m"], 1]
    return out


def _ga4_fast(frame, days, site=None):
    # same steps as ga4 chart
    dates = set(days)
    periods = [frame.range] + ([frame.compare] if frame.compare is not None else [])
    sums = [gasec._sum(days, dates, p) for p in periods]
    live = _ga4_cached_totals(site, periods) if site is not None and all(p.days > 0 for p in periods) else None
    if live:
        sums = live
    cur_m = gasec.metrics_of("main", sums[0])
    totals = {"cur": cur_m, "prev": None, "change": None}
    series = {"cur": gasec._series([gasec._sum(days, dates, b) if b else None for b in frame.buckets]), "prev": None}
    if frame.compare is not None:
        pbs = [D.DateRange(b.start, b.end) if b else None for b in frame.prev_buckets]
        series["prev"] = gasec._series([gasec._sum(days, dates, b) for b in pbs])
        prev_m = gasec.metrics_of("main", sums[1])
        totals["prev"] = prev_m
        totals["change"] = {m: gasec.change(cur_m[m], prev_m[m], m) for m in gastate.CHART_METRICS}
    return totals, series


def _ga4_compile(site, filters, user, rng):
    return gafilters.compile_filters(site, filters, user, rng)


def _uses_brand(state, user):
    return any(f.dim == "brand" for f in _expanded(state, user))


def _engine_numbers(site, state, user, frame, own):
    source = state.source
    eng = _engine(source)
    try:
        ctx = _site_ctx(site, state, user, frame, own)
        # empty range, skip live
        guard = offline.no_live() if ctx.range.end < ctx.range.start else nullcontext()
        with guard:
            out = eng.sections.chart(ctx)
    except StateError as e:
        if source != "ga4" and _uses_brand(state, user) and brand_predicate(site) is None:
            return _numbers(has_data=True, unavailable={"code": "no_brand", "message": gsec.MESSAGES["no_brand"]})
        return _numbers(has_data=True, unavailable={"code": "bad_filter", "message": str(e)})
    warnings = [w for w in out.get("warnings", []) if w not in frame.warnings and w not in QUIET]
    if out.get("unavailable"):
        return _numbers(has_data=True, live=out.get("live", False), unavailable=out["unavailable"],
                        warnings=warnings)
    totals = out["totals"]
    series = _align(frame, out)
    return _numbers(totals=totals, series=series, has_data=True, live=out.get("live", False), warnings=warnings)


def _align(frame, out):
    want = [_iso(b.start) for b in frame.buckets]
    got = [b["start"] for b in out["buckets"]]
    cur, prev = out["series"]["cur"], out["series"]["prev"]
    if got == want:
        return {"cur": cur, "prev": prev}
    idx = {s: n for n, s in enumerate(got)}
    pick = [idx.get(s) for s in want]

    def remap(series):
        if series is None:
            return None
        return {m: [vals[k] if k is not None else None for k in pick] for m, vals in series.items()}

    prev_out = remap(prev) if frame.compare is not None else None
    return {"cur": remap(cur), "prev": prev_out}


def _fill(nums, frame, own_through):
    series = nums.get("series")
    if not series:
        return nums
    flat = not nums["has_data"]
    for m, vals in series["cur"].items():
        if m not in ADDITIVE:
            continue
        for n, b in enumerate(frame.buckets):
            if vals[n] is None and (flat or (b is not None and own_through is not None and b.start <= own_through)):
                vals[n] = 0
    if series.get("prev"):
        pbs = frame.prev_buckets or []
        for m, vals in series["prev"].items():
            if m not in ADDITIVE:
                continue
            for n in range(len(vals)):
                if vals[n] is None and n < len(pbs) and pbs[n] is not None:
                    vals[n] = 0
    return nums


def _key(site, state, frame, own, stamp, live, saved):
    view = replace(state.view, metrics=DEFAULT_METRICS[state.source], warnings=())
    material = [state.source, _engine(state.source).state.state_to_query(view), _iso(frame.through),
                _iso(frame.earliest), [_iso(x) for x in own] if own else None,
                [site.domain, site.brand_keywords, site.brand_regex, site.gsc_property, site.bing_site_url,
                 site.ga4_property], saved, bool(live)]
    return f"rtov:{state.source}:{site.pk}:{_digest([stamp, material])}"


def numbers_for(sites, state, user, frame, bounds, live=False, frames=None):
    if frames:
        out, groups = {}, defaultdict(list)
        for s in sites:
            groups[id(frames.get(s.pk, frame))].append(s)
        for group in groups.values():
            out.update(numbers_for(group, state, user, frames.get(group[0].pk, frame), bounds, live))
        return out
    source = state.source
    out = {}
    todo = []
    for s in sites:
        if registry.connected(s, source):
            todo.append(s)
        else:
            out[s.pk] = _not_connected(source)
    if not todo:
        return out
    stamps = _stamps(todo)
    saved = _saved_material(state, user)
    keys = {s.pk: _key(s, state, frame, bounds.get(s.pk), stamps.get(s.pk, 0), live, saved) for s in todo}
    hit = cache.get_many(list(keys.values()))
    missing = []
    for s in todo:
        v = hit.get(keys[s.pk])
        if v is None:
            missing.append(s)
        else:
            out[s.pk] = v
    if not missing:
        return out
    fresh = _compute(missing, state, user, frame, bounds, live)
    out.update(fresh)
    cache.set_many({keys[sid]: v for sid, v in fresh.items()
                    if not (v.get("unavailable") and v["unavailable"].get("code") == "live_error")}, TTL)
    return out


def _start_warnings(frame, own):
    # tab warnings, own first day
    first = own[0] if own else None
    if not first:
        return []
    out = []
    if frame.range.start < first:
        out.append(f"Data starts on {D.short_date(first)}. Earlier days have no data.")
    elif frame.compare is not None and frame.compare.start < first:
        out.append(f"The comparison period starts before the first day of data ({D.short_date(first)}).")
    return [w for w in out if w not in frame.warnings]


def _no_before(nums):
    if nums["totals"]:
        nums["totals"] = {**nums["totals"], "prev": None, "change": None}
    if nums["series"]:
        nums["series"] = {**nums["series"], "prev": None}


def _compute(sites, state, user, frame, bounds, live):
    source = state.source
    view = state.view
    out = {}
    # one read tells both
    per = _google_days(frame, view, [s.pk for s in sites]) if source == "google" and not view.filters else None
    if per is None:
        with_data = _has_data(source, view, frame, sites)
    else:
        with_data = {sid for sid, days in per.items() if any(a[1] > 0 for a in days.values())}
    busy = [s for s in sites if s.pk in with_data]
    brand = bool(view.filters) and source != "ga4" and _uses_brand(state, user)

    def nothing(own):
        totals, series = _zero(source, frame)
        return _numbers(totals=totals, series=series, through=own[1] if own else None)

    for s in sites:
        if s.pk in with_data:
            continue
        own = bounds.get(s.pk)
        if brand and brand_predicate(s) is None:
            out[s.pk] = _numbers(unavailable={"code": "no_brand", "message": gsec.MESSAGES["no_brand"]},
                                 through=own[1] if own else None)
            continue
        out[s.pk] = nothing(own)
    if not busy:
        return out
    behind = [s for s in busy if (bounds.get(s.pk) or (None, frame.through))[1] < frame.range.start]
    for s in behind:
        own = bounds[s.pk]
        out[s.pk] = nothing(own)
        out[s.pk]["warnings"].append(f"Data ends on {D.short_date(own[1])}.")
    busy = [s for s in busy if s.pk not in out]
    fast, slow = [], []
    if not view.filters:
        daily = _with_ga4_days([s.pk for s in busy]) if source == "ga4" else ()
        for s in busy:
            own = bounds.get(s.pk)
            if source == "bing" and (own is None or own[1] != frame.through):
                slow.append(s)
            elif source == "ga4" and s.pk not in daily:
                slow.append(s)
            else:
                fast.append(s)
    else:
        slow = busy
    ids = [s.pk for s in fast]
    own_frame = {s.pk: clipped(frame, (bounds.get(s.pk) or (None, None))[1]) for s in busy}
    if ids:
        if source == "google":
            results = {sid: _google_fast(own_frame[sid], per.get(sid, {})) for sid in ids}
        elif source == "bing":
            days, pos = _bing_rows(frame, ids)
            results = {sid: _bing_fast(frame, days.get(sid, {}), pos.get(sid, {})) for sid in ids}
        else:
            per = _ga4_days(frame, ids, bounds)
            by_id = {s.pk: s for s in fast}
            results = {sid: _ga4_fast(own_frame[sid], per.get(sid, {}), by_id[sid]) for sid in ids}
        for sid, (totals, series) in results.items():
            out[sid] = _numbers(totals=totals, series=series, has_data=True,
                                warnings=_start_warnings(frame, bounds.get(sid)))
    guard = nullcontext() if live else offline.no_live()
    with guard:
        for s in slow:
            out[s.pk] = _engine_numbers(s, state, user, frame, bounds.get(s.pk) or (None, frame.through))
    for s in busy:
        own = bounds.get(s.pk)
        nums = out[s.pk]
        nums["through"] = _iso(own[1]) if own else None
        mine = own_frame[s.pk]
        nums["comparable"] = False if mine.short else gcontext.comparable(mine.compare, mine.range, own[0] if own else None)
        if view.search_type in AI_TYPES and nums["comparable"] is False:
            _no_before(nums)
        if own and own[1] < frame.through:
            _add(nums["warnings"], f"Data ends on {D.short_date(own[1])}.")
        _fill(nums, own_frame[s.pk], own[1] if own else None)
    return out


def visible_portfolios(user):
    return (access.portfolios_for(user).select_related("owner")
            .prefetch_related("sites", "shared_with").order_by("name", "id"))


def visible_migrations(user):
    q = Q(owner=user) | Q(shared=True)
    qs = SiteMigration.objects.filter(q)
    if not access.is_admin(user) or access.key_sites(user) is not None:
        mine = access.sites_for(user)
        qs = qs.filter(from_site__in=mine, to_site__in=mine)
    return qs.distinct().select_related("owner", "from_site", "to_site").order_by("name", "id")


def share_users(user):
    if not access.is_admin(user):
        return []
    from django.contrib.auth import get_user_model

    qs = get_user_model().objects.filter(is_active=True).exclude(pk=user.pk).order_by("username")
    return [{"id": u.pk, "username": u.get_username()} for u in qs]


def portfolio_sites(p, user):
    if access.is_admin(user) and access.key_sites(user) is None:
        return list(p.sites.all())
    ok = set(access.sites_for(user).values_list("pk", flat=True))
    return [s for s in p.sites.all() if s.pk in ok]


def portfolio_item(p, user):
    return {"id": p.pk, "name": p.name, "color": p.color, "shared": p.shared, "mine": p.owner_id == user.pk,
            "owner": access.name_for(user, p.owner), "sites": sorted(s.domain for s in portfolio_sites(p, user)),
            "can_edit": access.can_edit_portfolio(user, p),
            "shared_with": sorted(u.pk for u in p.shared_with.all()) if access.is_admin(user) else []}


def migration_item(m, user):
    return {"id": m.pk, "name": m.name, "from": m.from_site.domain, "to": m.to_site.domain, "shared": m.shared,
            "mine": m.owner_id == user.pk, "owner": access.name_for(user, m.owner)}


def _site_url(source, domain, query):
    url = reverse(registry.PAGE_URL[source], args=[domain])
    return f"{url}?{query}" if query else url


def _pick_metric(series, metric):
    if not series:
        return None
    prev = series.get("prev")
    return {"cur": series["cur"].get(metric), "prev": prev.get(metric) if prev else None}


def sort_cards(cards, sort, metric):
    ordered = sorted(cards, key=lambda c: c["domain"])
    if sort == "az":
        return ordered
    inv = metric == "position"

    def best(v):
        return v if inv else -v

    def key(c):
        t = c.get("totals") or {}
        cur = (t.get("cur") or {}).get(metric)
        ch = (t.get("change") or {}).get(metric) or {}
        if sort == "total":
            return (2, 0) if cur is None else (0, best(cur))
        # no data, no growth
        if c.get("has_data") is False:
            return (2, 0)
        if sort == "growth":
            v = ch.get("abs")
            return (2, 0) if v is None else (0, best(v))
        if ch.get("new"):
            return (0, best(cur or 0))
        p = ch.get("pct")
        return (2, 0) if p is None else (1, best(p))

    return sorted(ordered, key=key)


def _memberships(user, ids):
    out = defaultdict(list)
    through = Portfolio.sites.through.objects.filter(
        portfolio__in=access.portfolios_for(user), site_id__in=ids).order_by(
        "portfolio__name", "portfolio_id")
    for sid, pid in through.values_list("site_id", "portfolio_id"):
        out[sid].append(pid)
    return out


def _frame_for(state, sites):
    connected = [s for s in sites if registry.connected(s, state.source)]
    bounds = site_bounds(state.source, state.view, connected)
    earliest, through = _common(state.source, bounds)
    return build_frame(state.source, state.view, earliest, through), bounds


def _card(site, nums, state, query, group, pref, portfolios, index=None):
    metric = state.view.metrics[0]
    return {
        "domain": site.domain, "name": site.name, "group": group,
        "favourite": bool(pref and pref.favourite), "hidden": bool(pref and pref.hidden),
        "portfolios": portfolios, "url": _site_url(state.source, site.domain, query),
        "connected": nums["connected"], "has_data": nums["has_data"], "live": nums["live"],
        "unavailable": nums["unavailable"], "warnings": nums["warnings"], "through": nums.get("through"),
        "totals": nums["totals"], "series": _pick_metric(nums["series"], metric), "index": index,
        "comparable": nums["comparable"],
    }


def _window(frame, shared, end):
    # buckets null means the shared ones
    cut = clipped(frame, end)
    own = frame is not shared
    empty = cut.range.days < 1
    return {"range": None if empty else range_info(cut), "compare": None if empty else compare_info(cut),
            "buckets": bucket_json(frame) if own else None, "prev_buckets": prev_bucket_json(frame) if own else None}


def _header(state, frame):
    return {
        "source": state.source, "query": overview_query(state, frame), "through": _iso(frame.through),
        "range": range_info(frame), "compare": compare_info(frame), "buckets": bucket_json(frame),
        "prev_buckets": prev_bucket_json(frame),
    }


def _warnings(state, frame):
    out = list(state.warnings)
    for w in frame.warnings:
        _add(out, w)
    return out


def overview(user, state):
    sites = list(access.sites_for(user).filter(active=True).order_by("domain"))
    prefs = {p.site_id: p for p in UserSitePref.objects.filter(user=user)}
    hidden = {sid for sid, p in prefs.items() if p.hidden}
    favs = {sid for sid, p in prefs.items() if p.favourite and not p.hidden}
    shown = sites if state.hidden else [s for s in sites if s.pk not in hidden]
    frame, bounds = _frame_for(state, shown)
    check_filters(state, user)
    frames = own_frames(state, frame, bounds)
    nums = numbers_for(shown, state, user, frame, bounds, frames=frames)
    unfinished = unfinished_days(state, [s for s in shown if s.pk in bounds])
    query = site_query(state, frame)
    members = _memberships(user, [s.pk for s in shown])
    index = idx.index_pct_by_site([s.pk for s in shown])
    scores = score.for_sites(shown, bounds) if state.source == "google" else {}
    groups = {"favourites": [], "others": [], "hidden": []}
    for s in shown:
        g = "hidden" if s.pk in hidden else "favourites" if s.pk in favs else "others"
        end = bounds[s.pk][1] if s.pk in bounds else None
        card = {**_card(s, nums[s.pk], state, query, g, prefs.get(s.pk), members.get(s.pk, []), index.get(s.pk)),
                **_window(frames.get(s.pk, frame), frame, end), "unfinished": _iso(unfinished.get(s.pk)),
                "score": scores.get(s.pk)}
        if s.pk in frames and card["has_data"]:
            card["warnings"] = [*card["warnings"], f"Data ends on {D.short_date(end)}."]
        groups[g].append(card)
    metric = state.view.metrics[0]
    cards = []
    for g in ("favourites", "others", "hidden"):
        cards += sort_cards(groups[g], state.sort, metric)
    active_ids = {s.pk for s in sites}
    hidden_n = len(hidden & active_ids)
    return {
        **_header(state, frame), "metric": metric, "sort": state.sort, "hidden": state.hidden,
        "counts": {"sites": len(sites), "favourites": len(favs & active_ids),
                   "others": len(sites) - hidden_n - len(favs & active_ids), "hidden": hidden_n},
        "cards": cards, "warnings": _warnings(state, frame),
    }


def _sum(vals):
    vals = [v for v in vals if v is not None]
    return sum(vals) if vals else None


def _num(v, nd=2):
    if v is None:
        return None
    r = round(float(v), nd)
    return int(r) if r == int(r) else r


def _combine_point(points, source):
    out = {}
    if source == "ga4":
        for m in ("sessions", "engaged"):
            s = _sum([p.get(m) for p in points])
            out[m] = int(round(s)) if s is not None else None
        for m in ("key_events", "revenue"):
            out[m] = _num(_sum([p.get(m) for p in points]))
        out["eng_rate"] = round(out["engaged"] / out["sessions"], 4) if out["sessions"] else None
        users = [p.get("users") for p in points]
        out["users"] = sum(users) if users and all(u is not None for u in users) else None
        return out
    c = _sum([p.get("clicks") for p in points])
    i = _sum([p.get("impressions") for p in points])
    out["clicks"], out["impressions"] = c, i
    out["ctr"] = round(c / i, 4) if c is not None and i else None
    pairs = [(p.get("position"), p.get("impressions")) for p in points]
    pairs = [(pos, imp) for pos, imp in pairs if pos is not None and imp]
    den = sum(imp for _, imp in pairs)
    out["position"] = round(sum(pos * imp for pos, imp in pairs) / den, 1) if den else None
    return out


def _combine_series(per_site, which, source, n):
    rows = []
    for k in range(n):
        points = []
        for nums in per_site:
            s = nums["series"][which]
            if s is None:
                continue
            points.append({m: vals[k] for m, vals in s.items()})
        rows.append(_combine_point(points, source) if points else None)
    ms = CHART_METRICS[source]
    return {m: [r[m] if r else None for r in rows] for m in ms}


def combine(per_site, metrics, source):
    per_site = [p for p in per_site if p.get("series")]
    if not per_site:
        return {"cur": {m: [] for m in metrics}, "prev": None}
    n = len(next(iter(per_site[0]["series"]["cur"].values())))
    cur = _combine_series(per_site, "cur", source, n)
    has_prev = all(p["series"].get("prev") for p in per_site)
    prev = _combine_series(per_site, "prev", source, n) if has_prev else None
    return {"cur": {m: cur[m] for m in metrics}, "prev": {m: prev[m] for m in metrics} if prev else None}


def combine_totals(per_site, source):
    per_site = [p for p in per_site if p.get("totals")]
    if not per_site:
        return None
    cur = _combine_point([p["totals"]["cur"] for p in per_site], source)
    out = {"cur": cur, "prev": None, "change": None}
    if all(p["totals"].get("prev") for p in per_site):
        prev = _combine_point([p["totals"]["prev"] for p in per_site], source)
        out["prev"] = prev
        out["change"] = {m: _change(source, cur[m], prev[m], m) for m in CHART_METRICS[source]}
    return out


def _left_out(n, label):
    if n == 1:
        return f"1 site has no {label} data and is left out."
    return f"{n} sites have no {label} data and are left out."


def group_view(kind, obj, sites, state, user):
    source = state.source
    metrics = list(state.view.metrics)
    want = metrics + ([state.split] if state.split and state.split not in metrics else [])
    live = kind == "migration"
    frame, bounds = _frame_for(state, sites)
    check_filters(state, user)
    nums = numbers_for(sites, state, user, frame, bounds, live=live)
    query = site_query(state, frame)
    head = {"kind": kind, "id": obj.pk, "name": obj.name, "shared": obj.shared, "mine": obj.owner_id == user.pk,
            "can_edit": kind == "portfolio" and access.can_edit_portfolio(user, obj), "owner": access.name_for(user, obj.owner),
            "source": source, "view": state.split or "all", "metrics": metrics,
            **_header(state, frame)}
    if kind == "portfolio":
        head["color"] = obj.color
    else:
        head["color"] = PORTFOLIO_COLORS[0]
        head["from"], head["to"] = obj.from_site.domain, obj.to_site.domain
    warnings = _warnings(state, frame)
    entries, used = [], []
    off = {"not_connected": 0, "other": 0}
    for n, s in enumerate(sites):
        v = nums[s.pk]
        series = None
        if v["series"]:
            prev = v["series"].get("prev")
            series = {"cur": {m: v["series"]["cur"][m] for m in want},
                      "prev": {m: prev[m] for m in want} if prev else None}
        entry = {"domain": s.domain, "name": s.name, "color": PORTFOLIO_COLORS[n % len(PORTFOLIO_COLORS)],
                 "url": _site_url(source, s.domain, query), "connected": v["connected"], "has_data": v["has_data"],
                 "live": v["live"], "unavailable": v["unavailable"], "warnings": v["warnings"],
                 "through": v.get("through"), "comparable": v["comparable"], "totals": v["totals"], "series": series}
        if kind == "migration":
            entry["role"] = "from" if s.pk == obj.from_site_id else "to"
        entries.append(entry)
        if not v["connected"]:
            off["not_connected"] += 1
        elif v["unavailable"]:
            off["other"] += 1
        else:
            used.append(v)
    if off["not_connected"]:
        warnings.append(_left_out(off["not_connected"], registry.LABELS[source]))
    if off["other"]:
        n = off["other"]
        warnings.append(f"{n} site{'s' if n > 1 else ''} could not load with these filters and "
                        f"{'are' if n > 1 else 'is'} left out.")
    if source == "ga4" and len(used) > 1:
        warnings.append(CURRENCY)
    out = {**head, "totals": None, "series": None, "sites": entries, "comparable": None, "warnings": warnings,
           "unavailable": None}
    if not sites:
        out["unavailable"] = {"code": "empty", "message": EMPTY}
        return out
    if used:
        out["totals"] = combine_totals(used, source)
        flags = [v["comparable"] for v in used if v["comparable"] is not None]
        out["comparable"] = all(flags) if flags else None
        out["series"] = combine(used, want, source)
    return out


def _presets(frame):
    out = []
    for p in D.PRESETS:
        if p["id"] == "custom":
            out.append({**p, "start": None, "end": None})
            continue
        r = D.preset_range(p["id"], frame.through)
        out.append({"id": p["id"], "label": D.preset_label(p["id"], frame.through), "group": p["group"],
                    "start": _iso(r.start), "end": _iso(r.end)})
    return out


def _compare_options(frame):
    view = frame.state
    out = []
    for mode, label in (("off", "Disabled"), ("prev", "Previous Period"), ("yoy", "Year Over Year"),
                        ("pm", "Previous Month"), ("custom", "Custom")):
        r = None
        if mode in ("prev", "yoy", "pm"):
            r = D.comparison_range(replace(view, compare=mode), frame.range)
        elif mode == "custom" and view.compare == "custom":
            r = frame.compare
        out.append({"id": mode, "label": label, "start": _iso(r.start) if r else None,
                    "end": _iso(r.end) if r else None})
    return out


def _cached_list(name, ids, compute):
    stamp = SyncRun.objects.filter(site_id__in=ids, ok=True).aggregate(m=Max("finished"))["m"]
    key = f"rtov:list:{name}:{_digest([sorted(ids), stamp and stamp.timestamp()])}"
    v = cache.get(key)
    if v is None:
        v = compute()
        cache.set(key, v, TTL)
    return v


def _source_meta(state, frame, ids):
    source = state.source
    if source == "google":
        def countries():
            codes = list(GscCountryDay.objects.filter(site_id__in=ids).order_by().values("country")
                         .annotate(i=Sum("impressions")).order_by("-i", "-country").values_list("country", flat=True))
            return [{"code": c, "iso2": country_info(c)[0], "name": country_info(c)[1]} for c in codes]

        types = set(GscTypeSiteDay.objects.filter(site_id__in=ids, impressions__gt=0).order_by()
                    .values_list("search_type", flat=True).distinct())
        web = GscSiteDay.objects.filter(site_id__in=ids).exists()
        return {
            "search_types": [{"id": t, "label": gsec.SEARCH_TYPE_LABELS[t],
                              "has_data": web if t == "web" else t in types} for t in gsec.SEARCH_TYPE_LABELS],
            "countries": _cached_list("gsc-countries", ids, countries),
            "devices": [{"code": k, "label": v} for k, v in DEVICE_LABELS.items()],
        }
    if source == "bing":
        return {"weekly": True}
    span = {"site_id__in": ids, "date__gte": frame.range.start, "date__lte": frame.range.end}

    def countries():
        codes = (Ga4CountryDay.objects.filter(site_id__in=ids).order_by().values("country")
                 .annotate(s=Sum("sessions")).order_by("-s", "-country").values_list("country", flat=True))
        return [{"code": c, "iso2": "" if c == "ZZ" else c.lower(), "name": gafilters.country_name(c)} for c in codes]

    def devices():
        codes = (Ga4DeviceDay.objects.filter(site_id__in=ids).order_by().values("device")
                 .annotate(s=Sum("sessions")).order_by("-s", "-device").values_list("device", flat=True))
        return [{"code": d, "label": gafilters.device_label(d)} for d in codes]

    srcs = (Ga4SourceDay.objects.filter(**span).order_by().values("source", "medium").annotate(s=Sum("sessions"))
            .order_by("-s", "source", "medium").values_list("source", "medium")[:50])
    ev = {}
    for name, key, n in (Ga4EventDay.objects.filter(**span).order_by().values("event_name", "is_key_event")
                         .annotate(n=Sum("event_count")).values_list("event_name", "is_key_event", "n")):
        k, c = ev.get(name, (False, 0))
        ev[name] = (k or key, c + (n or 0))
    events = sorted(ev.items(), key=lambda x: (not x[1][0], -x[1][1], x[0]))
    return {
        "countries": _cached_list("ga4-countries", ids, countries),
        "devices": _cached_list("ga4-devices", ids, devices),
        "sources": [f"{s} / {m}" for s, m in srcs],
        "events": [{"name": n, "is_key_event": k} for n, (k, _) in events],
    }


def overview_meta(user, state, sites=None):
    active = list(access.sites_for(user).filter(active=True).order_by("domain"))
    if sites is None:
        hidden = set(UserSitePref.objects.filter(user=user, hidden=True).values_list("site_id", flat=True))
        sites = active if state.hidden else [s for s in active if s.pk not in hidden]
    frame, bounds = _frame_for(state, sites)
    view = state.view
    saved = [{"id": sf.id, "name": sf.name, "site": None, "params": sf.params}
             for sf in SavedFilter.objects.filter(user=user, site__isnull=True).order_by("name", "id")]
    ids = [s.pk for s in sites if registry.connected(s, state.source)]
    out = {
        "source": state.source,
        "through": _iso(frame.through),
        "earliest": _iso(frame.earliest),
        "min_date": _iso(frame.floor),
        "query": overview_query(state, frame),
        "state": {"range": view.range_id, "start": _iso(view.start), "end": _iso(view.end), "g": frame.granularity,
                  "cmp": view.compare, "cstart": _iso(view.cstart), "cend": _iso(view.cend),
                  "mw": view.match_weekdays, "chg": view.change, "trend": view.trend, "m": list(view.metrics),
                  "f": [f.raw for f in view.filters], "sort": state.sort, "hidden": state.hidden,
                  "view": state.split or "all"},
        "range": range_info(frame),
        "compare": compare_info(frame),
        "granularities": frame.granularities,
        "presets": _presets(frame),
        "compare_options": _compare_options(frame),
        "chips": chips(state, user),
        "saved_filters": saved,
        **_source_meta(state, frame, ids),
        "sources": [{"id": s, "label": registry.LABELS[s], "sites": sum(registry.connected(x, s) for x in active)}
                    for s in registry.SOURCES],
        "metrics": list(CHART_METRICS[state.source]),
        "sorts": [{"id": s, "label": SORT_LABELS[s]} for s in SORTS],
        "portfolios": [portfolio_item(p, user) for p in visible_portfolios(user)],
        "migrations": [migration_item(m, user) for m in visible_migrations(user)],
        "share_users": share_users(user),
        "colors": list(PORTFOLIO_COLORS),
        "brand_configured": access.sites_for(user).filter(active=True).exclude(brand_keywords="", brand_regex="").exists(),
        "warnings": _warnings(state, frame),
    }
    if state.source == "google":
        out["state"]["type"] = view.search_type
    return out


GROUP_SECTIONS = {"google": ("queries", "pages", "countries", "devices", "counting"),
                  "bing": ("queries", "pages", "counting"), "ga4": ()}
_WWW = re.compile(r"^https?://(www\.)?", re.I)


def _clip(ctx, end):
    # frame dates, own data end
    if end is None or end >= ctx.range.end:
        return ctx
    if ctx.compare is not None:
        ctx.compare = _cut(ctx.compare, ctx.shift(end))
    ctx.range = D.DateRange(ctx.range.start, end)
    wk = ctx.memo.get("weekly")
    if wk and wk[0].end > end:
        ctx.memo["weekly"] = (D.DateRange(wk[0].start, end), _cut(wk[1], wk[2](end)) if wk[1] else wk[1], wk[2])
    return ctx


def _site_ctx(site, state, user, frame, own):
    bounds = lambda s, st: (own[0], frame.through)  # noqa: E731
    if state.source == "bing":
        return _clip(bctx.build_context(site, state.view, user=user, bounds=bounds), own[1])
    if state.source == "ga4":
        return _clip(gcontext.build_context(site, state.view, user, bounds=bounds, compile=_ga4_compile), own[1])
    return _clip(gcontext.build_context(site, state.view, user, bounds=bounds), own[1])


def _merge_agg(a, b):
    if b is None:
        return a
    if a is None:
        return list(b)
    return [x + y for x, y in zip(a, b)]


def _section_row(section, key, site):
    if section == "queries":
        return {"label": key, "site": site.domain, "filter": f"query:equals:{key}"}
    if section == "pages":
        return {"label": _WWW.sub("", key), "url": key, "site": site.domain, "filter": None}
    if section == "countries":
        iso2, name = country_info(key)
        return {"label": name, "code": key, "iso2": iso2, "filter": f"country:include:{key}"}
    return {"label": DEVICE_LABELS.get(key, str(key).title()), "code": key, "filter": f"device:include:{key}"}


def _left(n):
    return f"{n} site{'s' if n > 1 else ''} left out: no data for these filters."


def _group_list(sites, state, user, frame, bounds, section, tab, metric, limit):
    from .data import Data as GData, Unavailable
    from .bing.data import Data as BData

    eng = _engine(state.source)
    store, owner, warnings = {}, {}, []
    live, left = False, 0
    for s in sites:
        try:
            ctx = _site_ctx(s, state, user, frame, bounds[s.pk])
            data = (BData if state.source == "bing" else GData)(ctx)
            spec = eng.sections.SPECS[section](ctx, data)
        except (Unavailable, StateError):
            left += 1
            continue
        live = live or data.live
        for w in data.warnings:
            _add(warnings, w)
        for k, c, p in spec.items:
            slot = store.setdefault(k, [None, None])
            slot[0], slot[1] = _merge_agg(slot[0], c), _merge_agg(slot[1], p)
            # the site with most clicks
            n = c[0] if c else 0
            if k not in owner or n > owner[k][0]:
                owner[k] = (n, s)
    if left:
        warnings.append(_left(left))
    items = [(k, v[0], v[1]) for k, v in store.items()]
    ranked, notice = gsec.rank(frame, items, tab, metric)
    rows = []
    for k, c, p in ranked[:limit]:
        row = {"key": k, **_section_row(section, k, owner[k][1]), "cur": gsec.metrics_of(c), "prev": None,
               "change": None}
        if frame.compare is not None:
            row["prev"] = gsec.metrics_of(p)
            row["change"] = gsec.change(row["cur"][metric], row["prev"][metric], metric)
        rows.append(row)
    return {"tab": tab, "metric": metric, "total_rows": len(ranked), "rows": rows, "notice": notice, "live": live,
            "warnings": warnings}


def _group_counting(sites, state, user, frame, bounds):
    eng = _engine(state.source)
    outs, warnings, left = [], [], 0
    for s in sites:
        try:
            out = eng.sections.query_counting(_site_ctx(s, state, user, frame, bounds[s.pk]))
        except StateError:
            left += 1
            continue
        if out.get("unavailable"):
            left += 1
            continue
        outs.append(out)
    if left:
        warnings.append(_left(left))
    if not outs:
        return {"buckets": bucket_json(frame), "prev_buckets": None, "series": None, "avg": None, "change": None,
                "live": False, "warnings": warnings}
    starts = [b["start"] for b in outs[0]["buckets"]]
    keep = [o for o in outs if [b["start"] for b in o["buckets"]] == starts]
    keys = gsec.COUNT_BUCKETS

    def add_series(which):
        if any(o["series"][which] is None for o in keep):
            return None
        return {k: [_sum([o["series"][which][k][n] for o in keep]) for n in range(len(starts))] for k in keys}

    def add_avg(which):
        if any(o["avg"][which] is None for o in keep):
            return None
        return {k: (round(_sum([o["avg"][which][k] for o in keep]), 1)
                    if _sum([o["avg"][which][k] for o in keep]) is not None else None) for k in keys}

    cur_avg, prev_avg = add_avg("cur"), add_avg("prev")
    return {
        "buckets": outs[0]["buckets"], "prev_buckets": outs[0]["prev_buckets"],
        "series": {"cur": add_series("cur"), "prev": add_series("prev")},
        "avg": {"cur": cur_avg, "prev": prev_avg},
        "change": {k: gsec.change(cur_avg[k], prev_avg[k], "count") for k in keys} if prev_avg else None,
        "live": any(o.get("live") for o in keep), "warnings": warnings, "per": outs[0].get("per", "day"),
        "capped": any(o.get("capped") for o in keep),
    }


def _fair(frame, state, sites, bounds):
    # one late site fakes a rise
    if state.view.search_type not in AI_TYPES or frame.compare is None:
        return frame
    have = _has_data(state.source, state.view, frame, sites)
    first = max((bounds[s.pk][0] for s in sites if s.pk in have), default=None)
    if first is None or gcontext.comparable(frame.compare, frame.range, first):
        return frame
    return replace(frame, compare=None, shift=None, short=gcontext.too_early(first))


def _refused(state, user, section):
    kind = state.view.search_type
    if kind not in AI_TYPES:
        return None
    gone = AI_GONE[kind]
    code = "non_web" if section in ("queries", "counting") else "no_devices" if section == "devices" and "device" in gone else None
    if any(f.dim in gone or f.dim in ("brand", "pos", "preset") for f in _expanded(state, user)):
        code = "non_web_filter"
    return {"code": code, "message": gsec.AI_MESSAGES[kind][code]} if code else None


def group_section(kind, obj, sites, state, user, section, tab="all", metric="clicks", limit=10):
    if section not in GROUP_SECTIONS[state.source]:
        raise ValueError(section)
    frame, bounds = _frame_for(state, sites)
    check_filters(state, user)
    usable = [s for s in sites if registry.connected(s, state.source) and bounds.get(s.pk)]
    live = kind == "migration"
    stamps = _stamps(usable)
    view = replace(state.view, metrics=DEFAULT_METRICS[state.source], warnings=())
    key = "rtov:sec:" + _digest([kind, obj.pk, [(s.pk, stamps.get(s.pk), s.brand_keywords, s.brand_regex) for s in usable],
                                 _engine(state.source).state.state_to_query(view), state.source, _iso(frame.through),
                                 section, tab, metric, limit, _saved_material(state, user), live])
    out = cache.get(key)
    if out is None:
        frame = _fair(frame, state, usable, bounds)
        guard = nullcontext() if live else offline.no_live()
        gone = _refused(state, user, section)
        read = [] if gone else usable
        with guard:
            if section == "counting":
                body = _group_counting(read, state, user, frame, bounds)
            else:
                body = _group_list(read, state, user, frame, bounds, section, tab, metric, limit)
        out = {"section": section, "range": range_info(frame), "compare": compare_info(frame), "sites": len(usable),
               "unavailable": gone if usable else {"code": "empty", "message": "No site here has data for this."},
               **body}
        if frame.short:
            _add(out["warnings"], frame.short)
        cache.set(key, out, TTL)
    return out
