from dataclasses import dataclass
from datetime import date
from urllib.parse import quote, urlencode

METRICS = ("clicks", "impressions", "ctr", "position")
SEARCH_TYPES = ("web", "ai", "ai_disc", "discover", "news", "image", "video")
RANGE_IDS = ("1d", "7d", "14d", "28d", "lw", "tm", "lm", "tq", "lq", "ytd",
             "3m", "6m", "8m", "12m", "16m", "2y", "3y", "custom")
COMPARE_IDS = ("off", "prev", "pm", "yoy", "custom")
GRANULARITIES = ("day", "week", "month")

OPS = ("contains", "not_contains", "equals", "not_equals", "regex", "not_regex", "any", "not_any")
POSITION_FILTERS = ("top3", "top10", "top20", "11to20")
PRESETS_F = ("paa", "longtail", "llm")
DEVICES = ("DESKTOP", "MOBILE", "TABLET")


@dataclass(frozen=True)
class Filter:
    dim: str
    op: str
    value: str | tuple[str, ...]
    raw: str


@dataclass(frozen=True)
class ViewState:
    range_id: str = "28d"
    start: date | None = None
    end: date | None = None
    granularity: str | None = None
    compare: str = "prev"
    cstart: date | None = None
    cend: date | None = None
    match_weekdays: bool = True
    change: str = "pct"
    trend: bool = True
    metrics: tuple[str, ...] = ("clicks",)
    search_type: str = "web"
    filters: tuple[Filter, ...] = ()
    warnings: tuple[str, ...] = ()


def split_items(value, seps="\n"):
    if isinstance(value, (list, tuple)):
        parts = [str(v) for v in value]
    else:
        parts = [str(value or "")]
        for sep in seps:
            parts = [x for p in parts for x in p.split(sep)]
    out = []
    for p in parts:
        p = p.strip()
        if p and p not in out:
            out.append(p)
    return out


def _codes(value, upper):
    out = []
    for c in str(value).split(","):
        c = c.strip()
        c = c.upper() if upper else c.lower()
        if c and c not in out:
            out.append(c)
    return out


def parse_filter(raw):
    if not isinstance(raw, str) or not raw:
        return None
    parts = raw.split(":", 2)
    dim = parts[0]
    op = parts[1] if len(parts) > 1 else ""
    rest = parts[2] if len(parts) > 2 else ""
    if dim in ("query", "page"):
        if len(parts) < 3 or op not in OPS:
            return None
        if op in ("any", "not_any"):
            items = split_items(rest.replace("\r", "\n"))
            return Filter(dim, op, tuple(items), raw) if items else None
        if not rest.strip():
            return None
        return Filter(dim, op, rest, raw)
    if dim in ("country", "device"):
        if op not in ("include", "exclude"):
            return None
        codes = _codes(rest, upper=dim == "device")
        if not codes:
            return None
        if dim == "country" and not all(len(c) == 3 and c.isalpha() for c in codes):
            return None
        if dim == "device" and not all(c in DEVICES for c in codes):
            return None
        return Filter(dim, op, tuple(codes), raw)
    if dim == "brand":
        return Filter(dim, op, "", raw) if op in ("only", "exclude") and not rest else None
    if dim == "pos":
        return Filter(dim, op, "", raw) if op in POSITION_FILTERS and not rest else None
    if dim == "preset":
        return Filter(dim, op, "", raw) if op in PRESETS_F and not rest else None
    if dim in ("cluster", "group", "saved"):
        return Filter(dim, "", op, raw) if op.isdigit() and len(parts) == 2 else None
    if dim == "priority":
        return Filter(dim, "", "", raw) if not op and not rest else None
    return None


def _date(value):
    try:
        return date.fromisoformat(value) if value else None
    except ValueError:
        return None


def parse_state(qd, metrics=METRICS, default_metrics=("clicks",), search_types=SEARCH_TYPES, parse=None):
    parse = parse or parse_filter
    allowed = metrics
    warnings = []

    def get(name):
        v = qd.get(name)
        return v.strip() if isinstance(v, str) else ""

    range_id = get("range") or "28d"
    if range_id not in RANGE_IDS:
        warnings.append(f"Unknown date range {range_id}. Showing 28 days.")
        range_id = "28d"
    start = end = None
    if range_id == "custom":
        start, end = _date(get("start")), _date(get("end"))
        if not start or not end:
            warnings.append("Custom range needs a start and end date. Showing 28 days.")
            range_id, start, end = "28d", None, None

    g = get("g") or None
    if g and g not in GRANULARITIES:
        warnings.append(f"Unknown interval {g}.")
        g = None

    cmp = get("cmp") or "prev"
    if cmp not in COMPARE_IDS:
        warnings.append(f"Unknown comparison {cmp}. Using the previous period.")
        cmp = "prev"
    cstart = cend = None
    if cmp == "custom":
        cstart, cend = _date(get("cstart")), _date(get("cend"))
        if not cstart or not cend:
            warnings.append("Custom comparison needs a start and end date. Using the previous period.")
            cmp, cstart, cend = "prev", None, None

    metrics = []
    for m in get("m").split(","):
        m = m.strip()
        if m in allowed and m not in metrics:
            metrics.append(m)
    metrics = tuple(metrics[:4]) or tuple(default_metrics)

    stype = get("type") or "web"
    if stype not in search_types:
        warnings.append(f"Unknown search type {stype}. Showing Web.")
        stype = "web"

    raws = qd.getlist("f") if hasattr(qd, "getlist") else list(qd.get("f") or [])
    filters, seen = [], set()
    for raw in raws:
        if raw in seen:
            continue
        seen.add(raw)
        f = parse(raw)
        if f is None:
            warnings.append(f"Filter ignored: {raw}")
            continue
        filters.append(f)

    return ViewState(
        range_id=range_id, start=start, end=end, granularity=g, compare=cmp, cstart=cstart, cend=cend,
        match_weekdays=get("mw") != "0", change="abs" if get("chg") == "abs" else "pct",
        trend=get("trend") != "0", metrics=metrics, search_type=stype, filters=tuple(filters),
        warnings=tuple(warnings),
    )


def _encode(pairs):
    return urlencode(pairs, quote_via=quote)


def state_to_query(state, default_metrics=("clicks",)):
    pairs = []
    if state.range_id != "28d":
        pairs.append(("range", state.range_id))
    if state.range_id == "custom":
        pairs += [("start", state.start.isoformat()), ("end", state.end.isoformat())]
    if state.granularity:
        pairs.append(("g", state.granularity))
    if state.compare != "prev":
        pairs.append(("cmp", state.compare))
    if state.compare == "custom":
        pairs += [("cstart", state.cstart.isoformat()), ("cend", state.cend.isoformat())]
    if not state.match_weekdays:
        pairs.append(("mw", "0"))
    if state.change != "pct":
        pairs.append(("chg", state.change))
    if not state.trend:
        pairs.append(("trend", "0"))
    if tuple(state.metrics) != tuple(default_metrics):
        pairs.append(("m", ",".join(state.metrics)))
    if state.search_type != "web":
        pairs.append(("type", state.search_type))
    pairs += [("f", f.raw) for f in state.filters]
    return _encode(pairs)


def filters_to_query(filters):
    return _encode([("f", f.raw) for f in filters])
