from dataclasses import replace

from django.http import QueryDict

from tracker.analytics import state as gstate
from tracker.analytics.filters import filter_label
from tracker.analytics.state import Filter, ViewState  # noqa: F401

METRICS = gstate.METRICS
DEFAULT_METRIC = "clicks"
DIMS = ("query", "page", "brand", "pos", "cluster", "group", "priority", "preset", "saved")
UNSUPPORTED = ("country", "device")
SEARCH_TYPES = ("web",)


def parse_filter(raw):
    f = gstate.parse_filter(raw)
    return f if f is not None and f.dim in DIMS else None


def ignored(f):
    return f"Filter ignored on Bing: {filter_label(None, f)}"


def parse_state(qd):
    raws = qd.getlist("f") if hasattr(qd, "getlist") else list(qd.get("f") or [])
    keep, notes = [], []
    for raw in raws:
        f = gstate.parse_filter(raw)
        if f is not None and f.dim in UNSUPPORTED:
            if ignored(f) not in notes:
                notes.append(ignored(f))
            continue
        keep.append(raw)
    q = QueryDict(mutable=True)
    for key in qd:
        if key != "f":
            q.setlist(key, qd.getlist(key) if hasattr(qd, "getlist") else [qd.get(key)])
    q.setlist("f", keep)
    st = gstate.parse_state(q, metrics=METRICS, default_metrics=(DEFAULT_METRIC,), search_types=SEARCH_TYPES,
                            parse=parse_filter)
    return replace(st, warnings=st.warnings + tuple(notes)) if notes else st


def state_to_query(state):
    return gstate.state_to_query(state, default_metrics=(DEFAULT_METRIC,))


def filters_to_query(filters):
    return gstate.filters_to_query(filters)
