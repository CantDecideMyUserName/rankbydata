import re
from dataclasses import replace
from urllib.parse import urlsplit

from django.http import QueryDict

from tracker.analytics import state as gstate
from tracker.analytics.countries import COUNTRIES
from tracker.analytics.state import OPS, Filter, split_items

CHART_METRICS = ("sessions", "engaged", "eng_rate", "key_events", "revenue", "users")
METRICS = CHART_METRICS + ("event_count", "views")
DEFAULT_METRIC = "sessions"
DEFAULTS = ("sessions",)
PRESETS = ("organic", "llm", "referral", "social")
LABEL = "GA4"
_DEVICE = re.compile(r"^[a-z][a-z ]{0,19}$")
_EVENT = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_ .-]{0,99}$")
ALPHA2 = {a3.upper(): a2.upper() for a3, (a2, _) in COUNTRIES.items() if a2}
ALPHA2["ZZZ"] = "ZZ"


def to_path(value):
    v = value.strip()
    if not re.match(r"^https?://", v, re.I):
        return v
    parts = urlsplit(v)
    return (parts.path or "/") + (f"?{parts.query}" if parts.query else "")


def _codes(rest, fn):
    out = []
    for c in rest.split(","):
        c = fn(c.strip())
        if c is None:
            return None
        if c and c not in out:
            out.append(c)
    return out or None


def _country(c):
    c = c.upper()
    if len(c) == 3:
        c = ALPHA2.get(c, "")
    return c if len(c) == 2 and c.isalpha() else None


def _device(c):
    c = c.lower()
    return c if _DEVICE.match(c) else None


def _event(c):
    return c if _EVENT.match(c) else None


def parse_filter(raw):
    if not isinstance(raw, str) or not raw:
        return None
    parts = raw.split(":", 2)
    dim = parts[0]
    op = parts[1] if len(parts) > 1 else ""
    rest = parts[2] if len(parts) > 2 else ""
    if dim in ("page", "source"):
        if len(parts) < 3 or op not in OPS:
            return None
        if op in ("any", "not_any"):
            items = split_items(rest.replace("\r", "\n"))
            if dim == "page":
                items = split_items([to_path(i) for i in items])
            if not items:
                return None
            return Filter(dim, op, tuple(items), f"{dim}:{op}:" + "\n".join(items))
        if not rest.strip():
            return None
        value = to_path(rest) if dim == "page" and op not in ("regex", "not_regex") else rest
        return Filter(dim, op, value, f"{dim}:{op}:{value}")
    if dim in ("country", "device", "event"):
        if op not in ("include", "exclude") or len(parts) < 3:
            return None
        codes = _codes(rest, {"country": _country, "device": _device, "event": _event}[dim])
        if not codes:
            return None
        return Filter(dim, op, tuple(codes), f"{dim}:{op}:{','.join(codes)}")
    if dim == "preset":
        return Filter(dim, op, "", raw) if op in PRESETS and len(parts) == 2 else None
    if dim in ("group", "saved"):
        return Filter(dim, "", op, raw) if op.isdigit() and len(parts) == 2 else None
    if dim in ("priority", "seo"):
        return Filter(dim, "", "", raw) if len(parts) == 1 else None
    return None


def foreign_label(raw):
    f = gstate.parse_filter(raw)
    if f is None:
        return None
    from tracker.analytics.filters import filter_label

    try:
        return filter_label(None, f)
    except Exception:  # noqa: BLE001
        return raw


def sort_filters(raws):
    keep, warnings = [], []
    for raw in raws:
        f = parse_filter(raw)
        if f is not None:
            if f.raw not in keep:
                keep.append(f.raw)
            continue
        label = foreign_label(raw)
        warnings.append(f"Filter ignored on {LABEL}: {label}" if label else f"Filter ignored: {raw}")
    return keep, warnings


def parse_state(qd):
    raws = qd.getlist("f") if hasattr(qd, "getlist") else list(qd.get("f") or [])
    keep, warnings = sort_filters(raws)
    clean = QueryDict(mutable=True)
    for k in qd:
        if k != "f":
            clean.setlist(k, qd.getlist(k) if hasattr(qd, "getlist") else [qd[k]])
    clean.setlist("f", keep)
    st = gstate.parse_state(clean, metrics=CHART_METRICS, default_metrics=DEFAULTS, search_types=("web",),
                            parse=parse_filter)
    return replace(st, warnings=st.warnings + tuple(warnings))


def state_to_query(state):
    return gstate.state_to_query(state, default_metrics=DEFAULTS)


def filters_to_query(filters):
    return gstate.filters_to_query(filters)
